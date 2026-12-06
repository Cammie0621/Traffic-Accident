import argparse
import contextlib
import csv
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Support running this test file directly as well as unittest discovery.
from utils.location_normalization import (  # noqa: E402
    VERSION,
    normalize_locations,
    summarize_hotspots,
    normalization_summary,
)
from utils.spatial_normalization import RoadNetwork
from scripts.enrich_locations import (  # noqa: E402
    recover_position_fields,
    run,
)

A = '臺北市大安區忠孝東路4段'
B = '臺北市大安區敦化南路1段'


def record(location, major='交叉路口', city='臺北市', conflict=False, **changes):
    row = {
        'city': city,
        'location': location,
        'location_raw': location,
        'latitude': 25.03,
        'longitude': 121.56,
        'coordinate_valid': True,
        'position_type_raw': major,
        'position_subtype_raw': '十字路口',
        'position_type_conflict': conflict,
        'deaths': 1,
        'injuries': 2,
    }
    row.update(changes)
    return row


def normalized(*rows):
    frame = pd.DataFrame(rows)
    frame['accident_id'] = [f'case-{n}' for n in range(len(frame))]
    return normalize_locations(frame, RoadNetwork([]))


class LocationNormalizationTests(unittest.TestCase):
    def test_replaces_legacy_hotspot_columns_and_preserves_the_source(self):
        frame = pd.DataFrame([
            record(A + ' / ' + B, accident_id='a', hotspot_key='old-key', hotspot_evidence_id='old-id'),
            record(B + '與忠孝東路四段口', accident_id='b', hotspot_key='other-old-key'),
        ], index=[10, 5])
        result = normalize_locations(frame, RoadNetwork([]))
        pd.testing.assert_frame_equal(result[frame.columns.difference(['hotspot_key', 'hotspot_evidence_id'])],
                                      frame[frame.columns.difference(['hotspot_key', 'hotspot_evidence_id'])])
        self.assertNotIn('hotspot_evidence_id', result)
        self.assertEqual(result.hotspot_key.nunique(), 1)
        self.assertEqual(result.hotspot_kind.tolist(), ['junction', 'junction'])
        pd.testing.assert_frame_equal(result, normalize_locations(result, RoadNetwork([])))

    def test_review_and_missing_sites_are_counted_separately(self):
        rows = normalized(
            record(A + '39號前0.0公尺', '路段'),
            record(A + '88號', '路段'),
            record('國道1號 374K+321', coordinate_valid=False),
            record('', coordinate_valid=False),
        )
        table, coverage = summarize_hotspots(rows, top_n=1)
        self.assertEqual(table['accidents'].tolist(), [2])
        self.assertEqual(table['deaths'].tolist(), [2])
        self.assertEqual(table['injuries'].tolist(), [4])
        self.assertEqual(coverage['total_cases'], 4)
        self.assertEqual(coverage['located_text_cases'], 2)
        self.assertEqual(coverage['review_cases'], 1)
        self.assertEqual(coverage['missing_location_cases'], 1)
        self.assertEqual(normalization_summary(rows)['review_reasons'], {'highway_mileage_outside_route': 1})

    def test_a_whole_national_route_groups_across_selected_cities(self):
        rows = normalized(
            record('臺北市南港區國道三號15公里300公尺', '路段', city='臺北市'),
            record('臺中市西屯區國道3號181.4K', '路段', city='臺中市'),
        )
        table, coverage = summarize_hotspots(rows)
        self.assertEqual(table['city'].tolist(), ['臺中市、臺北市'])
        self.assertEqual(table['hotspot_label'].tolist(), ['國道 3 號'])
        self.assertEqual(table['accidents'].tolist(), [2])
        self.assertEqual(coverage['shown_cases'], 2)
        self.assertEqual(normalization_summary(rows)['groups'], 1)
        self.assertEqual(rows.hotspot_mileage_label.tolist(), ['15 公里 300 公尺', '181 公里 400 公尺'])

    def test_duplicate_ids_rejected_before_casualty_sum(self):
        result = normalized(record(A + ' / ' + B), record(B + ' / ' + A))
        result['accident_id'] = 'duplicate'
        with self.assertRaisesRegex(ValueError, 'must be unique'):
            summarize_hotspots(result)

    def test_top_n_requires_positive_integer(self):
        result = normalized(record(A + ' / ' + B))
        for n in [0, -1, True, 1.5]:
            with self.assertRaises(ValueError):
                summarize_hotspots(result, n)


class SourceRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        rows = [
            {
                '當事者順位': '01',
                '發生地點': A + ' / ' + B,
                '事故位置大類別名稱': '交叉路口',
                '事故位置子類別名稱': '十字路口',
            },
            {
                '當事者順位': '2',
                '發生地點': A + ' / ' + B,
                '事故位置大類別名稱': '路段',
                '事故位置子類別名稱': '一般路段',
            },
            {
                '當事者順位': '1.0',
                '發生地點': A + ' / ' + B,
                '事故位置大類別名稱': '路段',
                '事故位置子類別名稱': '一般路段',
            },
        ]
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
        archive = self.root / '2025.zip'
        with zipfile.ZipFile(archive, 'w') as zipped:
            zipped.writestr(
                'fixture.csv', buffer.getvalue().encode('utf-8-sig')
            )
        self.meta = {'sources': [{
            'year': 2025,
            'archive': '2025.zip',
            'sha256': hashlib.sha256(archive.read_bytes()).hexdigest(),
            'members': [{'name': 'fixture.csv'}],
        }]}
        self.acc = pd.DataFrame({
            'accident_id': ['a', 'b'],
            'source_file': ['2025/fixture.csv'] * 2,
            'source_record': [1, 3],
            'location_raw': [rows[0]['發生地點'], rows[2]['發生地點']],
        })
        self.part = pd.DataFrame({
            'accident_id': ['a', 'a', 'b'],
            'source_file': ['2025/fixture.csv'] * 3,
            'source_record': [1, 2, 3],
        })

    def test_source_positions_recovered_and_conflict_flagged(self):
        result = recover_position_fields(
            self.acc, self.part, self.meta, self.root
        )
        self.assertEqual(result.accident_id.tolist(), ['a', 'b'])
        self.assertEqual(result.position_type_raw.tolist(), ['交叉路口', '路段'])
        self.assertEqual(result.position_type_conflict.tolist(), [True, False])

    def test_source_checksum_mismatch_stops_recovery(self):
        self.meta['sources'][0]['sha256'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'checksum'):
            recover_position_fields(self.acc, self.part, self.meta, self.root)

    def test_wrong_source_pointer_stops_recovery(self):
        self.acc.loc[0, 'source_record'] = 2
        with self.assertRaisesRegex(ValueError, 'pointers'):
            recover_position_fields(self.acc, self.part, self.meta, self.root)

    def test_same_address_source_pointer_must_match_accident_id(self):
        swapped = self.acc.assign(source_record=[3, 1])
        with self.assertRaisesRegex(ValueError, 'accident IDs'):
            recover_position_fields(swapped, self.part, self.meta, self.root)


class EnrichmentOutputTests(unittest.TestCase):
    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.data = Path(temp_dir.name) / 'processed'
        self.samples = Path(temp_dir.name) / 'samples'
        for directory in (self.data, self.samples):
            directory.mkdir()
            (directory / 'metadata.json').write_text('{}', encoding='utf-8')
        (self.data / 'data_quality.json').write_text('{}', encoding='utf-8')
        self.cases = normalized(record(A + ' / ' + B), record(A, '路段'))
        self.cases.to_parquet(self.data / 'accidents.parquet', index=False)
        self.args = argparse.Namespace(
            data_dir=self.data,
            output_dir=None,
            raw_dir=self.data,
            sample_dir=self.samples,
            output_sample_dir=None,
            osm=[],
            official_roads=None,
            refresh_source=False,
        )
        loader = patch('scripts.enrich_locations.load_road_network', return_value=(RoadNetwork([]), {'version': VERSION}))
        loader.start()
        self.addCleanup(loader.stop)

    def test_incompatible_sample_leaves_existing_output_unchanged(self):
        original_sample = self.cases.assign(
            accident_id=['case-0', 'out-of-scope']
        )
        original_sample.to_parquet(
            self.samples / 'accidents.parquet', index=False
        )
        paths = [*self.data.iterdir(), *self.samples.iterdir()]
        before = {path: path.read_bytes() for path in paths}

        with self.assertRaisesRegex(ValueError, 'Sample accident IDs'):
            run(self.args)

        after = {path: path.read_bytes() for path in paths}
        self.assertEqual(before, after)

    def test_missing_sample_participants_fails_before_writing(self):
        self.cases.to_parquet(
            self.samples / 'accidents.parquet', index=False
        )
        target = self.samples.with_name('rebuilt_samples')
        self.args.output_sample_dir = target
        before = {path: path.read_bytes() for path in self.data.iterdir()}

        with self.assertRaisesRegex(
            FileNotFoundError, 'Missing sample participants file'
        ):
            run(self.args)

        after = {path: path.read_bytes() for path in self.data.iterdir()}
        self.assertEqual(before, after)
        self.assertFalse(target.exists())

    def test_shared_full_and_sample_output_is_rejected_before_writes(self):
        sample = self.cases.iloc[:1]
        sample.to_parquet(self.samples / 'accidents.parquet', index=False)
        sample[['accident_id']].to_parquet(
            self.samples / 'participants.parquet', index=False
        )
        self.args.output_sample_dir = self.data

        paths = [*self.data.iterdir(), *self.samples.iterdir()]
        before = {path: path.read_bytes() for path in paths}

        with self.assertRaisesRegex(ValueError, 'must be separate'):
            run(self.args)

        after = {path: path.read_bytes() for path in paths}
        self.assertEqual(before, after)

    def test_compatible_sample_preserves_its_order(self):
        original_sample = self.cases.iloc[::-1]
        original_sample.to_parquet(
            self.samples / 'accidents.parquet', index=False
        )

        with contextlib.redirect_stdout(io.StringIO()):
            run(self.args)

        actual = pd.read_parquet(self.samples / 'accidents.parquet')
        self.assertEqual(
            actual['accident_id'].tolist(),
            original_sample['accident_id'].tolist(),
        )
        sample_meta = json.loads(
            (self.samples / 'metadata.json').read_text(encoding='utf-8')
        )
        self.assertEqual(sample_meta['location_normalization']['version'], VERSION)


if __name__ == '__main__':
    unittest.main()
