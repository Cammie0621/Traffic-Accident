"""Conservative hotspot grouping; source addresses and case identities
are retained.

Police position type gates intersection rules. Reversal is permitted only for
an exact, district-qualified road pair in the versioned evidence registry.
Unverified or ambiguous addresses retain an order-sensitive text fallback.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import unicodedata

import pandas as pd

VERSION = 'hotspot-v1'
REGISTRY_PATH = (
    Path(__file__).resolve().parents[1]
    / 'data/reference/verified_intersections.json'
)
NEW_COLUMNS = [
    'position_type_raw',
    'position_subtype_raw',
    'position_type_conflict',
    'location_district',
    'hotspot_kind',
    'hotspot_key',
    'hotspot_label',
    'hotspot_rule',
    'hotspot_review_required',
    'hotspot_evidence_id',
]
INTERSECTION_TYPES = {'交岔路口', '交叉路口'}
CITIES = ('臺北市', '新北市', '桃園市', '臺中市', '臺南市', '高雄市')
NUMERALS = {
    '零': 0,
    '〇': 0,
    '一': 1,
    '二': 2,
    '兩': 2,
    '三': 3,
    '四': 4,
    '五': 5,
    '六': 6,
    '七': 7,
    '八': 8,
    '九': 9}


def _text(value):
    if isinstance(value, str):
        return value.strip()
    return '' if pd.isna(value) else str(value).strip()


def _number(match):
    token, unit = match.groups()
    if token.isdigit():
        return str(int(token)) + unit
    # Only positional tokens followed by 段/巷/弄 are converted; road names
    # such as 三民路, 十全路 and 八德路 remain untouched.
    digit = '[一二兩三四五六七八九]'
    canonical = (
        rf'(?:[零〇一二兩三四五六七八九]|十{digit}?|{digit}十{digit}?'
        rf'|{digit}百(?:零{digit}|{digit}十{digit}?)?)'
    )
    if not re.fullmatch(canonical, token):
        return match[0]
    total = current = 0
    for char in token:
        if char in NUMERALS:
            current = NUMERALS[char]
        elif char in {'十', '百'}:
            total += (current or 1) * ({'十': 10, '百': 100}[char])
            current = 0
    return str(total + current) + unit


def _format(value):
    text = unicodedata.normalize('NFKC', _text(value)).replace('台', '臺')
    text = re.sub(r'\s+', ' ', text).strip()
    return re.sub(r'([零〇一二兩三四五六七八九十百\d]+)\s*(段|巷|弄)', _number, text)


def _road_body(road, allow_junction_suffix=False):
    road = re.sub(r'\s+', '', road)
    if allow_junction_suffix:
        if road.endswith('路口'):
            road = road[:-1]
        elif road.endswith('口'):
            road = road[:-1]
    if re.fullmatch(
        r'[^\s/()（）,，;；號]+?(?:大道|路|街)(?:\d+段)?'
        r'(?:\d+(?:之\d+)?巷)?(?:\d+(?:之\d+)?弄)?',
        road,
    ):
        return road
    return None


def _road(value, allow_junction_suffix=False, formatted=False):
    """Parse only fully qualified, exact street names; no house/offset
    guessing.
    """
    value = value if formatted else _format(value)
    city = next((c for c in CITIES if value.startswith(c)), None)
    if city is None:
        return None
    rest = value[len(city):]
    match = re.fullmatch(r'([^\s/]{1,5}?區)\s*(.+)', rest)
    if not match:
        return None
    district, road = match.groups()
    road = _road_body(road, allow_junction_suffix)
    if road is None:
        return None
    return city, district, road


@lru_cache(maxsize=8)
def _registry(path, mtime):
    raw = Path(path).read_bytes()
    data = json.loads(raw)
    lookup = {}
    for entry in data['intersections']:
        source_url = entry.get('source_url')
        if (
            entry.get('verified') is not True
            or not isinstance(source_url, str)
            or not source_url.startswith('https://')
        ):
            raise ValueError('Registry entry needs verification evidence')
        roads = tuple(sorted(entry['roads']))
        if len(roads) != 2 or roads[0] == roads[1]:
            raise ValueError('Registry entry needs two distinct roads')

        city, district = entry['city'], entry['district']
        if city not in CITIES or not district.endswith('區'):
            raise ValueError(
                'Registry entry needs a supported city and district'
            )
        for road in roads:
            parsed = _road(city + district + road)
            if parsed is None or parsed[2] != road:
                raise ValueError(
                    'Registry roads must use canonical full section/lane names'
                )
        key = (city, district, roads)
        if key in lookup:
            raise ValueError('Duplicate verified intersection')
        lookup[key] = entry
    return lookup, hashlib.sha256(raw).hexdigest()


def registry_info(path=None):
    path = Path(path or REGISTRY_PATH)
    lookup, digest = _registry(str(path.resolve()), path.stat().st_mtime_ns)
    return lookup, {
        'version': VERSION,
        'registry_sha256': digest,
        'verified_intersections': len(lookup),
        'policy': (
            'police position type; exact district-qualified roads; '
            'curated physical intersection evidence; conservative fallback'
        ),
    }


def _mileage(value, formatted=False):
    """Return the normalized single mileage and whether it needs review."""
    value = value if formatted else _format(value)
    if not re.search(r'(?:國道?\s*\d+|臺\s*\d+(?:甲|乙|丙)?線)', value):
        return None, False

    pattern = (
        r'(?<![\d.])'
        r'(?:(?P<whole_km>\d+)\s*(?:'
        r'[Kk]\s*\+\s*(?P<plus_metres>\d+(?:\.\d+)?)(?:\s*(?:公尺|[Mm]))?'
        r'|公里\s*(?P<written_metres>\d+(?:\.\d+)?)\s*公尺'
        r')|(?P<decimal_km>\d+(?:\.\d+)?)\s*(?:公里|[Kk][Mm]?))'
        r'(?:處)?'
    )
    matches = list(re.finditer(pattern, value))
    if not matches:
        return None, False
    if len(matches) != 1:
        return None, True

    match = matches[0]
    before, after = value[:match.start()], value[match.end():]
    range_separator = r'(?:至|到|[-~–—])'
    if re.search(rf'\d\s*{range_separator}\s*$', before):
        return None, True
    if re.match(rf'\s*(?:[+\d]|\.\d|{range_separator}\s*\d)', after):
        return None, True

    try:
        if match['whole_km'] is not None:
            tail = Decimal(match['plus_metres'] or match['written_metres'])
            if not 0 <= tail < 1000:
                return None, True
            metres = Decimal(match['whole_km']) * 1000 + tail
        else:
            metres = Decimal(match['decimal_km']) * 1000

        if not metres.is_finite() or metres != metres.to_integral_value():
            return None, True
        label = format((metres / 1000).normalize(), 'f') + 'K'
    except InvalidOperation:
        return None, True

    return before + label + after, False


def _key(payload):
    raw = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(
            ',',
            ':')).encode('utf-8')
    return VERSION+':'+hashlib.sha256(raw).hexdigest()


class LocationNormalizer:
    def __init__(self, registry_path=None):
        self.verified, self.metadata = registry_info(registry_path)

    @lru_cache(maxsize=100000)
    def one(self, city, location, major, minor, conflict=False):
        city = _text(city)
        source = _text(location)
        major = _text(major)
        minor = _text(minor)
        value = _format(source)
        district = ''
        evidence = ''
        review = False
        if not value:
            return ('', 'missing', '', '', 'missing', False, '')
        position = (
            'intersection' if major in INTERSECTION_TYPES else
            'road_segment' if major == '路段' else
            'interchange' if major == '交流道' else
            'other' if major == '其他' else 'unknown'
        )
        parts = re.split(r'\s*/\s*', value)
        parsed = [
            _road(p, position == 'intersection', formatted=True)
            for p in parts
        ]
        district_match = re.match(
            r'^(?:' + '|'.join(CITIES) + r')([^\s/]{1,5}?區)', value
        )
        if district_match:
            district = district_match[1]
        kind = position
        rule = 'text_fallback'
        label = source
        # Text fallback deliberately includes the unmodified A location. This
        # prevents precision/format cleanup from silently merging uncertain
        # sites.
        payload = [city, major, position, source]
        qualified = (
            len(parsed) == 2
            and all(p is not None for p in parsed)
            and parsed[0][:2] == parsed[1][:2]
            and parsed[0][0] == city
        )
        if conflict:
            kind = 'type_conflict'
            rule = 'position_type_conflict'
            review = True
            payload = [city, major, minor, kind, source]
        elif qualified and parsed[0] == parsed[1]:
            _, district, road = parsed[0]
            kind = (
                'intersection_unspecified'
                if position == 'intersection' else position
            )
            rule = (
                'same_road_unspecified'
                if position == 'intersection' else 'same_road_display'
            )
            label = (
                city + district + road
                + ('（路口未指明）' if position == 'intersection' else '')
            )
            payload = [city, major, kind, district, road]
            review = position == 'intersection'
        elif (
            len(parts) == 2
            and parts[0] == parts[1]
            and _road_body(parts[0], position == 'intersection')
        ):
            # Display a repeated bare road once without inventing a district
            # or merging it with other address strings.
            road = _road_body(parts[0], position == 'intersection')
            kind = (
                'intersection_unspecified'
                if position == 'intersection' else position
            )
            rule = 'same_road_unqualified'
            label = road + ('（路口未指明）' if position == 'intersection' else '')
            payload = [city, major, kind, source]
            review = True
        elif qualified and position == 'intersection':
            roads = tuple(sorted((parsed[0][2], parsed[1][2])))
            entry = self.verified.get((city, parsed[0][1], roads))
            if entry:
                district = parsed[0][1]
                kind = 'intersection_confirmed'
                rule = 'verified_intersection'
                evidence = entry['id']
                label = city + district + ' / '.join(roads)
                payload = [city, 'intersection', district, roads, entry['id']]
            else:
                kind = 'intersection_unverified'
                rule = 'unverified_intersection'
                review = True
        elif position == 'intersection':
            kind = 'intersection_unverified'
            rule = 'unparsed_intersection'
            review = True
        else:
            mileage, mileage_review = _mileage(value, formatted=True)
            if mileage is not None:
                kind = (
                    'interchange' if position == 'interchange' else 'highway'
                )
                label = mileage
                rule = 'highway_mileage'
                payload = [city, major, kind, mileage]
            elif (
                not mileage_review
                and len(parsed) == 1
                and parsed[0] is not None
                and parsed[0][0] == city
            ):
                _, district, road = parsed[0]
                # Exact full-road segment can share the display-collapsed key.
                label = city + district + road
                rule = 'exact_road'
                payload = [city, major, kind, district, road]
            review = mileage_review or position == 'unknown' or len(parts) > 1
        return (district, kind, _key(payload), label, rule, review, evidence)


def normalize_locations(accidents, registry_path=None):
    required = {
        'city',
        'location',
        'position_type_raw',
        'position_subtype_raw',
        'position_type_conflict',
    }
    if not required.issubset(accidents):
        raise ValueError('Missing position fields for advanced normalization')
    result = accidents.copy()
    normalizer = LocationNormalizer(registry_path)
    columns = [
        'location_district',
        'hotspot_kind',
        'hotspot_key',
        'hotspot_label',
        'hotspot_rule',
        'hotspot_review_required',
        'hotspot_evidence_id',
    ]
    rows = [
        normalizer.one(_text(c), _text(l), _text(p), _text(s), bool(f))
        for c, l, p, s, f in result[
            [
                'city',
                'location',
                'position_type_raw',
                'position_subtype_raw',
                'position_type_conflict',
            ]
        ].itertuples(index=False, name=None)
    ]
    for i, col in enumerate(columns):
        result[col] = [row[i] for row in rows]
    return result


def normalization_summary(accidents):
    return {
        'cases': len(accidents),
        'groups': int(
            accidents.loc[
                accidents.hotspot_key.ne(''), 'hotspot_key'
            ].nunique()
        ),
        'missing_location_cases': int(accidents.hotspot_key.eq('').sum()),
        'review_cases': int(accidents.hotspot_review_required.sum()),
        'position_type_conflicts': int(
            accidents.position_type_conflict.sum()
        ),
        'rules': {
            str(k): int(v)
            for k, v in accidents.hotspot_rule.value_counts().items()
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
    selected = accidents.loc[accidents.hotspot_key.ne('')].copy()
    fields = ['city', 'hotspot_key', 'hotspot_label', 'hotspot_kind']
    if selected.groupby(['city', 'hotspot_key'], observed=True)[
            ['hotspot_label', 'hotspot_kind']].nunique().gt(1).any().any():
        raise ValueError('A hotspot key has conflicting labels or types')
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
        selected.groupby(fields, observed=True, dropna=False)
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
    coverage = {
        'total_cases': len(accidents),
        'located_text_cases': len(selected),
        'missing_location_cases': len(accidents) - len(selected),
        'shown_cases': int(shown.accidents.sum()),
        'outside_top_n_cases': len(selected) - int(shown.accidents.sum()),
    }
    return shown, coverage
