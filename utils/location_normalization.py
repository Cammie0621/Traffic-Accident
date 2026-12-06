"""Build and summarize hotspot groups from the offline spatial rules."""
from collections import defaultdict
from dataclasses import replace

import pandas as pd

from utils.spatial_normalization import Match, _reported_location, _source_match, reported_district


VERSION = 'hotspot-spatial-v4'
JUNCTION_RADIUS = 25
ROAD_RADIUS = 25
EXPANDED_ROAD_RADIUS = 50
POSITION_COLUMNS = ('position_type_raw', 'position_subtype_raw', 'position_type_conflict')
HOTSPOT_COLUMNS = (
    'hotspot_key', 'hotspot_label', 'hotspot_kind', 'hotspot_rule',
    'hotspot_review_required', 'hotspot_review_reason', 'hotspot_mileage_label',
    'hotspot_match_distance_metres',
)
REPLACED_COLUMNS = (*HOTSPOT_COLUMNS, 'location_district', 'hotspot_evidence_id')
MATCH_COLUMNS = ('location', 'location_raw', 'position_type_raw', 'longitude', 'latitude', 'coordinate_valid')
GROUP_COLUMNS = ['city', 'hotspot_key', 'hotspot_label', 'hotspot_kind']


def _link_source_junctions(rows, matches):
    anchors = defaultdict(set)
    for row, match in zip(rows, matches):
        if match.reason or not match.key.startswith('osm-junction:'):
            continue
        source = _source_match(row, 'junction')
        if source and source.label == match.label:
            anchors[source.key].add(match.key)
    return [
        replace(match, key=next(iter(anchors[match.key])))
        if match.key.startswith('source-junction:') and len(anchors[match.key]) == 1 else match
        for match in matches
    ]


def scope_road_segments(accidents):
    """Group qualified road names in their reported district."""
    mask = accidents.hotspot_kind.eq('road_segment') & accidents.hotspot_key.ne('')
    if not mask.any():
        return accidents
    roads = accidents.loc[mask, ['city', 'location_raw', 'hotspot_key', 'hotspot_label']].copy()
    if roads.hotspot_key.str.startswith('road-segment:').any():
        raise ValueError('Road scoping expects the original proposed group labels')
    lookup = {raw: reported_district(raw) for raw in roads.location_raw.unique()}
    roads['district'] = roads.location_raw.map(lookup).astype('string')
    qualified = roads.district.notna()
    label = roads.hotspot_label.astype('string')
    district_name = roads.district.str.split('市', n=1).str[1]
    shared_names = roads.groupby(['city', 'hotspot_label'], observed=True)['district'].transform('nunique').gt(1)
    keys = roads.hotspot_key.astype('string').mask(qualified, 'road-segment:' + roads.district + ':' + label)
    labels = label.mask(qualified & shared_names, district_name + label)
    # A shared snapped point must not join unrelated streets named 中正路.
    accidents.loc[mask, 'hotspot_key'] = keys.to_numpy()
    accidents.loc[mask, 'hotspot_label'] = labels.to_numpy()
    return accidents


def normalize_locations(accidents, network, *, progress=None):
    missing = {'accident_id', *MATCH_COLUMNS} - set(accidents.columns)
    if missing:
        raise ValueError(f'Missing hotspot input columns: {sorted(missing)}')
    if not accidents.accident_id.is_unique:
        raise ValueError('Accident IDs must be unique before grouping hotspots')

    rows = accidents.loc[:, MATCH_COLUMNS]
    matches = []
    for index, row in enumerate(rows.itertuples(index=False), start=1):
        match = network.match(
            row, junction_radius=JUNCTION_RADIUS, road_radius=ROAD_RADIUS,
            expanded_road_radius=EXPANDED_ROAD_RADIUS,
        )
        if match.reason and not _reported_location(row):
            match = Match(kind='missing')
        matches.append(match)
        if progress and index % 100_000 == 0:
            progress(f'Grouped {index:,} / {len(rows):,} accident locations')
    matches = _link_source_junctions(rows.itertuples(index=False), matches)
    values = (
        (
            ('' if match.reason else match.key),
            ('' if match.reason else match.label),
            match.kind,
            match.reason or match.evidence or ('coordinates' if match.key else 'missing'),
            bool(match.reason),
            match.reason,
            match.mileage_label,
            match.distance_metres,
        )
        for match in matches
    )
    hotspots = pd.DataFrame(values, columns=HOTSPOT_COLUMNS, index=accidents.index)
    hotspots['hotspot_review_required'] = hotspots['hotspot_review_required'].astype(bool)
    grouped = pd.concat([
        accidents.drop(columns=list(REPLACED_COLUMNS), errors='ignore'),
        hotspots,
    ], axis=1, copy=False)
    return scope_road_segments(grouped)


def _validated_groups(ranked):
    groups = ranked[GROUP_COLUMNS].drop_duplicates()
    if groups.duplicated(['city', 'hotspot_key']).any():
        raise ValueError('A hotspot key has conflicting labels or types')
    return groups


def normalization_summary(accidents):
    ranked = accidents.hotspot_key.ne('')
    review = accidents.hotspot_review_required
    groups = _validated_groups(accidents.loc[ranked, GROUP_COLUMNS])
    national = groups.hotspot_key.str.startswith('national-route:')
    return {
        'cases': len(accidents),
        'grouped_cases': int(ranked.sum()),
        'groups': int((~national).sum()) + groups.loc[national, 'hotspot_key'].nunique(),
        'missing_location_cases': int((~ranked & ~review).sum()),
        'review_cases': int(review.sum()),
        'review_reasons': {
            str(reason): int(count)
            for reason, count in accidents.loc[review, 'hotspot_review_reason'].value_counts().items()
            if count
        },
        'position_type_conflicts': int(accidents.position_type_conflict.sum()),
        'rules': {
            str(rule): int(count) for rule, count in accidents.hotspot_rule.value_counts().items() if count
        },
    }


def summarize_hotspots(accidents, top_n=None):
    """Return text-site summary and coverage; caller applies non-coordinate
    filters.
    """
    required = {
        'accident_id',
        'city',
        'hotspot_key',
        'hotspot_label',
        'hotspot_kind',
        'deaths',
        'injuries',
    }
    if not required.issubset(accidents):
        raise ValueError('Advanced hotspot fields are required')
    if not accidents.accident_id.is_unique:
        raise ValueError(
            'Accident IDs must be unique before counting casualties')
    if top_n is not None and (isinstance(top_n, bool)
                              or not isinstance(top_n, int) or top_n < 1):
        raise ValueError('top_n must be a positive integer or None')
    ranked = accidents.hotspot_key.ne('')
    selected = accidents.loc[ranked].copy()
    national = selected.hotspot_key.str.startswith('national-route:')
    if national.any():
        national_cities = selected.loc[national].groupby('hotspot_key', observed=True)['city'].transform(
            lambda cities: '、'.join(sorted(set(cities)))
        )
        selected['city'] = selected['city'].astype('string')
        selected.loc[national, 'city'] = national_cities
    _validated_groups(selected)
    aggregations = {
        'accidents': ('accident_id', 'size'),
        'deaths': ('deaths', 'sum'),
        'injuries': ('injuries', 'sum'),
    }
    has_position_type = 'position_type_raw' in selected.columns
    if has_position_type:
        aggregations['position_type'] = ('position_type_raw', 'first')
        aggregations['position_type_count'] = (
            'position_type_raw', 'nunique'
        )

    summary = (
        selected.groupby(GROUP_COLUMNS, observed=True, dropna=False)
        .agg(**aggregations)
        .reset_index()
    )
    if has_position_type:
        type_counts = summary.pop('position_type_count')
        summary['position_type'] = (
            summary['position_type'].astype('string')
            .mask(type_counts.gt(1), '多種分類')
            .fillna('')
        )
    summary = summary.sort_values(
        [
            'accidents', 'deaths', 'injuries', 'city',
            'hotspot_label', 'hotspot_key',
        ],
        ascending=[False, False, False, True, True, True],
    ).reset_index(drop=True)
    shown = summary.head(top_n) if top_n is not None else summary
    review = int(accidents.loc[~ranked, 'hotspot_review_required'].sum()) if 'hotspot_review_required' in accidents else 0
    coverage = {
        'total_cases': len(accidents),
        'located_text_cases': len(selected),
        'missing_location_cases': len(accidents) - len(selected) - review,
        'review_cases': review,
        'shown_cases': int(shown.accidents.sum()),
        'outside_top_n_cases': len(selected) - int(shown.accidents.sum()),
    }
    return shown, coverage
