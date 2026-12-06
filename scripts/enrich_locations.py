"""Rebuild offline hotspot groups while preserving the source accident tables."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sys
import time
import zipfile

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Support direct invocation from the scripts directory.
from utils.location_normalization import (  # noqa: E402
    HOTSPOT_COLUMNS,
    POSITION_COLUMNS,
    REPLACED_COLUMNS,
    normalize_locations,
    normalization_summary,
)
from utils.road_network import add_road_arguments, load_road_network  # noqa: E402


def recover_position_fields(accidents, participants, metadata, raw_dir):
    """Validate source pointers and check all linked party type values."""
    records = []
    for source in metadata['sources']:
        archive_path = Path(raw_dir) / source['archive']
        with archive_path.open('rb') as stream:
            if (
                hashlib.file_digest(stream, 'sha256').hexdigest()
                != source['sha256']
            ):
                raise ValueError(
                    f'Source checksum differs: {archive_path.name}'
                )
        with zipfile.ZipFile(
            archive_path, metadata_encoding='cp950'
        ) as archive:
            for member in source['members']:
                name = f"{source['year']}/{member['name']}"
                a = accidents.loc[accidents.source_file.eq(name)].sort_values(
                    'source_record'
                )
                if a.empty:
                    continue
                p = participants.loc[
                    participants.source_file.eq(name)
                ].set_index('source_record')
                if not p.index.is_unique:
                    raise ValueError('Source record positions are not unique')
                pieces = []
                offset = 0
                fields = [
                    '當事者順位',
                    '發生地點',
                    '事故位置大類別名稱',
                    '事故位置子類別名稱',
                ]
                with archive.open(member['name']) as raw:
                    for chunk in pd.read_csv(
                        raw,
                        usecols=fields,
                        dtype=str,
                        keep_default_na=False,
                        encoding='utf-8-sig',
                        chunksize=50000,
                    ):
                        chunk.index = np.arange(
                            offset + 1, offset + len(chunk) + 1
                        )
                        offset += len(chunk)
                        selected = chunk.loc[chunk.index.isin(p.index)].copy()
                        for col in fields:
                            selected[col] = selected[col].str.strip()
                        pieces.append(
                            selected.join(
                                p[['accident_id']],
                                how='left',
                                validate='one_to_one',
                            )
                        )
                rows = pd.concat(pieces)
                if len(rows) != len(p) or not rows.index.is_unique:
                    raise ValueError('Not all source positions were recovered')
                first = rows.loc[a.source_record]
                first_rank = pd.to_numeric(
                    first['當事者順位'], errors='coerce'
                )
                if not first_rank.eq(1).all() or not np.array_equal(
                    first['發生地點'].to_numpy(),
                    a.location_raw.astype(str).to_numpy(),
                ):
                    raise ValueError(
                        'Source pointers do not match the existing case table'
                    )
                if not np.array_equal(
                    first['accident_id'].to_numpy(),
                    a['accident_id'].to_numpy(),
                ):
                    raise ValueError(
                        'Source pointers do not match accident IDs'
                    )
                conflict = (
                    rows.groupby('accident_id', observed=True)[fields[2:]]
                    .nunique(dropna=False)
                    .gt(1)
                    .any(axis=1)
                )
                out = pd.DataFrame({
                    'accident_id': a.accident_id.to_numpy(),
                    'position_type_raw': first[fields[2]].to_numpy(),
                    'position_subtype_raw': first[fields[3]].to_numpy(),
                    'position_type_conflict': (
                        a.accident_id.map(conflict).to_numpy()
                    ),
                })
                records.append(out)
                print(f'Recovered {name}: {len(out):,} cases', flush=True)
    if not records:
        raise ValueError('No position fields recovered')
    recovered = pd.concat(records, ignore_index=True)
    if not recovered.accident_id.is_unique or len(recovered) != len(accidents):
        raise ValueError('Position recovery does not cover exactly all cases')
    fields = recovered.set_index('accident_id').reindex(accidents.accident_id)
    result = accidents.copy()
    for col in [
        'position_type_raw', 'position_subtype_raw', 'position_type_conflict'
    ]:
        if fields[col].isna().any():
            raise ValueError('Missing case position type')
        result[col] = fields[col].to_numpy()
    return result


def _compact_new(frame):
    for col in (*POSITION_COLUMNS, *HOTSPOT_COLUMNS):
        if col not in frame or pd.api.types.is_numeric_dtype(frame[col]):
            continue
        frame[col] = frame[col].astype(
            'category' if frame[col].nunique(dropna=False) < 2000
            else 'string[pyarrow]'
        )
    return frame


def _json(path, value):
    temp = path.with_name(path.name + '.tmp')
    temp.write_text(
        json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8'
    )
    temp.replace(path)


def _table(path, frame):
    temp = path.with_name(path.name + '.tmp')
    _compact_new(frame).to_parquet(
        temp, index=False, engine='pyarrow', compression='zstd'
    )
    temp.replace(path)


def run(args):
    started = time.monotonic()
    data = Path(args.data_dir)
    output = Path(args.output_dir or data)
    original = pd.read_parquet(data / 'accidents.parquet')
    if not original.accident_id.is_unique:
        raise ValueError('Accident IDs are not unique')
    metadata = json.loads((data / 'metadata.json').read_text(encoding='utf-8'))
    quality = json.loads(
        (data / 'data_quality.json').read_text(encoding='utf-8')
    )
    recover_position = args.refresh_source or not set(POSITION_COLUMNS).issubset(original)
    if recover_position:
        parties = pd.read_parquet(
            data / 'participants.parquet',
            columns=['accident_id', 'source_file', 'source_record'],
        )
        if not parties.accident_id.isin(original.accident_id).all():
            raise ValueError('Orphan participant records')
        enriched = recover_position_fields(
            original, parties, metadata, args.raw_dir
        )
        del parties
    else:
        enriched = original
    network, info = load_road_network(args.osm, args.official_roads)
    enriched = normalize_locations(enriched, network, progress=lambda message: print(message, flush=True))
    del network
    # The equality check covers all old fields and preserves row order.
    replaced = set(REPLACED_COLUMNS)
    if recover_position:
        replaced.update(POSITION_COLUMNS)
    old_columns = [c for c in original if c not in replaced]
    pd.testing.assert_frame_equal(
        original[old_columns], enriched[old_columns], check_dtype=True
    )
    full_summary = normalization_summary(enriched)
    samples = Path(args.sample_dir)
    sample_path = samples / 'accidents.parquet'
    sample = None
    sample_metadata = {}
    sample_output = Path(args.output_sample_dir or samples)
    sample_participants = samples / 'participants.parquet'
    output_participants = sample_output / 'participants.parquet'
    copy_sample_participants = False
    if sample_path.exists():
        full_dirs = {data.resolve(), output.resolve()}
        sample_dirs = {samples.resolve(), sample_output.resolve()}
        if full_dirs & sample_dirs:
            raise ValueError(
                'Full-data and sample directories must be separate'
            )
        copy_sample_participants = (
            sample_participants.resolve() != output_participants.resolve()
        )
        if copy_sample_participants and not sample_participants.is_file():
            raise FileNotFoundError(
                f'Missing sample participants file: {sample_participants}'
            )
        sample_ids = pd.read_parquet(
            sample_path, columns=['accident_id']
        )['accident_id']
        if not sample_ids.isin(enriched['accident_id']).all():
            raise ValueError(
                'Sample accident IDs are missing from the input accident table'
            )

        sample = (
            enriched.set_index('accident_id')
            .loc[sample_ids]
            .reset_index()[enriched.columns]
        )
        if sample['accident_id'].tolist() != sample_ids.tolist():
            raise ValueError('Sample order differs')

        sample_metadata = json.loads(
            (samples / 'metadata.json').read_text(encoding='utf-8')
        )
        sample_metadata.update(
            location_normalization=info,
            location_normalization_summary=normalization_summary(sample),
        )

    output.mkdir(parents=True, exist_ok=True)
    for name in ['participants.parquet', 'coverage.parquet']:
        if (data / name).resolve() != (output / name).resolve():
            shutil.copy2(data / name, output / name)
    _table(output / 'accidents.parquet', enriched)
    metadata.update(
        location_normalization=info,
        location_normalization_summary=full_summary,
        location_enriched_at_utc=datetime.now(timezone.utc).isoformat(),
        location_enrichment_seconds=round(time.monotonic() - started, 2),
    )
    metadata['output_bytes'] = {
        p.name: p.stat().st_size for p in output.glob('*.parquet')
    }
    quality['location_normalization'] = metadata['location_normalization_summary']
    _json(output / 'metadata.json', metadata)
    _json(output / 'data_quality.json', quality)
    if sample is not None:
        sample_output.mkdir(parents=True, exist_ok=True)
        _table(sample_output / 'accidents.parquet', sample)
        if copy_sample_participants:
            shutil.copy2(sample_participants, output_participants)
        _json(sample_output / 'metadata.json', sample_metadata)
    print(
        json.dumps({
            'output_dir': str(output),
            'location_normalization': (
                metadata['location_normalization_summary']
            ),
            'seconds': round(time.monotonic() - started, 2),
        }, ensure_ascii=False, indent=2),
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--data-dir', type=Path, default=ROOT / 'data/processed'
    )
    parser.add_argument('--raw-dir', type=Path, default=ROOT / 'data/raw')
    parser.add_argument('--output-dir', type=Path)
    parser.add_argument(
        '--sample-dir', type=Path, default=ROOT / 'data/samples'
    )
    parser.add_argument('--output-sample-dir', type=Path)
    add_road_arguments(parser)
    parser.add_argument('--refresh-source', action='store_true')
    run(parser.parse_args())


if __name__ == '__main__':
    main()
