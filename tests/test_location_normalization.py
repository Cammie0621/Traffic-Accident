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
import zipfile

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Support running this test file directly as well as unittest discovery.
from utils.location_normalization import (  # noqa: E402
    normalize_locations,
    summarize_hotspots,
    normalization_summary,
)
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
    return normalize_locations(frame)


class LocationNormalizationTests(unittest.TestCase):
    def test_verified_reverse_pair_merged_only_for_police_intersections(self):
        result = normalized(
            record(A + ' / ' + B),
            record(B + ' / ' + A),
            record(A + ' / ' + B, '路段'),
            record(A + ' / ' + B, '其他'),
        )
        self.assertEqual(
            result.hotspot_key.iloc[0], result.hotspot_key.iloc[1]
        )
        self.assertEqual(result.hotspot_kind.iloc[0], 'intersection_confirmed')
        self.assertEqual(result.hotspot_key.nunique(), 3)
        self.assertTrue(result.hotspot_evidence_id.iloc[0])

    def test_new_verified_pairs_keep_road_segments_separate(self):
        pairs = [
            ('臺南市', '永康區', '中華路', '中正南路'),
            ('臺北市', '大同區', '鄭州路', '西寧北路'),
        ]
        for city, district, first_road, second_road in pairs:
            with self.subTest(city=city, district=district):
                first = city + district + first_road
                second = city + district + second_road
                result = normalized(
                    record(f'{first}口 / {second}口', city=city),
                    record(f'{second} / {first}', city=city),
                    record(f'{first} / {second}', '路段', city=city),
                )
                keys = result['hotspot_key'].tolist()
                self.assertEqual(keys[0], keys[1])
                self.assertNotEqual(keys[0], keys[2])
                self.assertEqual(
                    result['hotspot_rule'].iloc[:2].tolist(),
                    ['verified_intersection', 'verified_intersection'],
                )

    def test_unverified_pair_retains_order_and_review_flag(self):
        a = '臺北市大安區甲路'
        b = '臺北市大安區乙路'
        result = normalized(record(a + ' / ' + b), record(b + ' / ' + a))
        self.assertEqual(result.hotspot_key.nunique(), 2)
        self.assertTrue(result.hotspot_review_required.all())

    def test_cannot_infer_district_for_bare_second_road(self):
        result = normalized(
            record(A + ' / 敦化南路1段'),
            record('敦化南路1段 / ' + A),
        )
        self.assertEqual(result.hotspot_key.nunique(), 2)
        self.assertTrue(result.hotspot_rule.eq('unparsed_intersection').all())

    def test_districts_and_cities_do_not_cross_merge(self):
        result = normalized(
            record(A + ' / ' + B),
            record(
                A.replace('大安區', '信義區') + ' / '
                + B.replace('大安區', '信義區')
            ),
            record(A + ' / ' + B, city='新北市'),
        )
        self.assertEqual(result.hotspot_key.nunique(), 3)
        self.assertEqual(
            result.hotspot_kind.eq('intersection_confirmed').sum(), 1
        )

    def test_complete_lane_and_alley_names_are_not_dropped(self):
        result = normalized(
            record(A + ' / ' + B),
            record(A + '17巷 / ' + B),
            record(A + '17巷3弄 / ' + B),
            record(A.replace('4段', '3段') + ' / ' + B),
        )
        self.assertEqual(result.hotspot_key.nunique(), 4)
        self.assertEqual(
            result.hotspot_kind.eq('intersection_confirmed').sum(), 1
        )

    def test_section_numerals_and_explicit_junction_suffix_are_unified(self):
        result = normalized(
            record(A + ' / ' + B),
            record(B.replace('1段', '一段') + '口 / ' + A.replace('4段', '四段')),
        )
        self.assertEqual(result.hotspot_key.nunique(), 1)

    def test_same_road_intersection_is_unspecified_and_separate(self):
        road = '臺北市內湖區民權東路6段'
        result = normalized(
            record(road + ' / ' + road),
            record(road + ' / ' + road, '路段'),
            record(road, '路段'),
        )
        self.assertIn('路口未指明', result.hotspot_label.iloc[0])
        self.assertEqual(
            result.hotspot_kind.iloc[0], 'intersection_unspecified'
        )
        self.assertTrue(result.hotspot_review_required.iloc[0])
        self.assertEqual(
            result.hotspot_key.iloc[1], result.hotspot_key.iloc[2]
        )
        self.assertNotEqual(
            result.hotspot_key.iloc[0], result.hotspot_key.iloc[1]
        )

    def test_house_front_opposite_offsets_and_lanes_remain_distinct(self):
        base = '臺北市大安區甲路1段'
        rows = [
            record(base + s, '路段')
            for s in [
                '', '10號前', '10號對面', '10號前10公尺',
                '10號前20公尺', '5巷', '5巷3弄',
            ]
        ]
        result = normalized(*rows)
        self.assertEqual(result.hotspot_key.nunique(), len(rows))
        self.assertEqual(
            result.location.tolist(), [r['location'] for r in rows]
        )

    def test_ambiguous_chinese_numbers_are_not_guessed(self):
        base = '臺北市大安區甲路'
        result = normalized(
            *(record(base + s, '路段') for s in ['一二段', '二段', '一百一巷', '101巷'])
        )
        self.assertEqual(result.hotspot_key.nunique(), 4)

    def test_road_segment_junction_suffix_is_not_dropped(self):
        result = normalized(record(A, '路段'), record(A + '口', '路段'))
        self.assertEqual(result.hotspot_key.nunique(), 2)

    def test_bare_repeated_road_display_without_inventing_district(self):
        result = normalized(record('民權東路6段 / 民權東路6段'))
        self.assertEqual(result.location_district.iloc[0], '')
        self.assertEqual(result.hotspot_label.iloc[0], '民權東路6段（路口未指明）')
        self.assertTrue(result.hotspot_review_required.iloc[0])

    def test_highway_chainage_equivalence(self):
        prefix = '桃園市楊梅區國道1號 '
        result = normalized(
            record(prefix + '68公里900.0公尺處南側向外側', '路段', city='桃園市'),
            record(prefix + '68.9K南側向外側', '路段', city='桃園市'),
        )
        self.assertEqual(result.hotspot_key.nunique(), 1)
        self.assertTrue(result.hotspot_rule.eq('highway_mileage').all())

    def test_plus_chainage_uses_same_key_as_decimal_and_written_chainage(self):
        locations = [
            '臺南市歸仁區臺39線15K+610南向',
            '臺南市歸仁區臺39線15k+610m南向',
            '臺南市歸仁區臺39線15公里610公尺南向',
            '臺南市歸仁區臺39線15.61K南向',
        ]
        result = normalized(
            *(record(location, '路段', city='臺南市') for location in locations)
        )
        self.assertEqual(result.hotspot_key.nunique(), 1)
        self.assertTrue(
            result.hotspot_label.eq('臺南市歸仁區臺39線15.61K南向').all()
        )
        self.assertTrue(result.hotspot_rule.eq('highway_mileage').all())
        self.assertFalse(result.hotspot_review_required.any())

    def test_highway_direction_ramp_exit_and_route_kept(self):
        base = '桃園市楊梅區國道1號68.9K'
        locations = [
            base + '南向主線',
            base + '北向主線',
            base + '南向出口匝道',
            base + '南向入口匝道',
            base.replace('國道1號', '國道3號') + '南向主線',
        ]
        result = normalized(*(record(v, '路段', city='桃園市') for v in locations))
        self.assertEqual(result.hotspot_key.nunique(), len(locations))

    def test_invalid_ambiguous_mileage_stays_text(self):
        locations = [
            '國道1號68公里1900公尺南向',
            '國道1號68K至69K南向',
            '國道1號68.0001K南向',
        ]
        result = normalized(*(record(v, '路段') for v in locations))
        self.assertTrue(result.hotspot_rule.eq('text_fallback').all())
        self.assertEqual(result.hotspot_label.tolist(), locations)

    def test_ambiguous_chainage_is_preserved_and_flagged_for_review(self):
        locations = [
            '國道1號68至69公里北向',
            '國道1號68K至69K北向',
            '臺1線298-5K北向',
            '國道1號68K+1000北向',
            '國道1號68K+北向',
        ]
        result = normalized(
            *(record(location, '路段') for location in locations)
        )
        self.assertEqual(result.hotspot_label.tolist(), locations)
        self.assertTrue(result.hotspot_rule.eq('text_fallback').all())
        self.assertTrue(result.hotspot_review_required.all())

    def test_position_type_conflict_disables_verified_merge(self):
        result = normalized(
            record(A + ' / ' + B),
            record(B + ' / ' + A, conflict=True),
        )
        self.assertEqual(result.hotspot_key.nunique(), 2)
        self.assertEqual(result.hotspot_kind.iloc[1], 'type_conflict')

    def test_normalization_is_idempotent_and_preserves_all_input_fields(self):
        original = pd.DataFrame([
            record(A + ' / ' + B),
            record(A + '10號前', '路段'),
        ])
        original['accident_id'] = ['a', 'b']
        first = normalize_locations(original)
        pd.testing.assert_frame_equal(original, first[original.columns])
        pd.testing.assert_frame_equal(first, normalize_locations(first))

    def test_unverified_registry_entry_is_rejected(self):
        entry = {
            'id': 'unverified-junction',
            'city': '臺北市',
            'district': '大安區',
            'roads': ['忠孝東路4段', '敦化南路1段'],
            'source_url': 'https://example.org/junction',
            'verified': False,
        }
        data = pd.DataFrame([record(A + ' / ' + B)])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'registry.json'
            path.write_text(
                json.dumps({'intersections': [entry]}), encoding='utf-8'
            )
            with self.assertRaisesRegex(
                ValueError, 'needs verification evidence'
            ):
                normalize_locations(data, path)

    def test_no_missing_registry_silently_enables_merging(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'registry.json'
            path.write_text(
                json.dumps({'intersections': []}), encoding='utf-8'
            )
            data = pd.DataFrame([record(A + ' / ' + B), record(B + ' / ' + A)])
            result = normalize_locations(data, path)
            self.assertEqual(result.hotspot_key.nunique(), 2)

    def test_summary_counts_once_keeps_nonlocatable_and_reports_top_n(self):
        result = normalized(
            record(A + ' / ' + B, coordinate_valid=False),
            record(B + ' / ' + A),
            record('臺北市大安區甲路1號前', '路段'),
            record('', '其他'),
        )
        summary, scope = summarize_hotspots(result, top_n=1)
        self.assertEqual(scope, {
            'total_cases': 4,
            'located_text_cases': 3,
            'missing_location_cases': 1,
            'shown_cases': 2,
            'outside_top_n_cases': 1,
        })
        self.assertEqual(
            summary[['accidents', 'deaths', 'injuries']].iloc[0].tolist(),
            [2, 2, 4],
        )
        self.assertEqual(
            normalization_summary(result)['missing_location_cases'], 1
        )

    def test_summary_distinguishes_matching_labels_by_police_type(self):
        location = '桃園市楊梅區國道1號 71公里300.0公尺處南側向服務區'
        result = normalized(
            record(location, '其他', city='桃園市'),
            record(location, '路段', city='桃園市'),
        )
        summary, scope = summarize_hotspots(result)

        self.assertEqual(len(summary), 2)
        self.assertEqual(summary['hotspot_label'].nunique(), 1)
        self.assertEqual(set(summary['hotspot_kind']), {'highway'})
        self.assertEqual(
            summary.set_index('position_type')['accidents'].to_dict(),
            {'其他': 1, '路段': 1},
        )
        summary_without_type, scope_without_type = summarize_hotspots(
            result.drop(columns='position_type_raw')
        )
        pd.testing.assert_frame_equal(
            summary.drop(columns='position_type'), summary_without_type
        )
        self.assertEqual(scope, scope_without_type)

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
            registry_path=None,
            refresh_source=False,
        )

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
        self.assertEqual(sample_meta['pipeline_version'], 'annual-a-v5')


if __name__ == '__main__':
    unittest.main()
