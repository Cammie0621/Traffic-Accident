"""Match accident locations to a road network and their reported road names."""

from collections import defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from math import cos, isfinite, radians
import re
import unicodedata

import pandas as pd
from shapely import transform
from shapely.geometry import LineString, Point
from shapely.strtree import STRtree

from utils.cleaning import SIX_CITIES


INTERSECTION_TYPES = {'交岔路口', '交叉路口'}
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


# Measure the local matching radii in metres, using Taiwan's central latitude.
X_METRES = 111_195 * cos(radians(24))
Y_METRES = 111_195
PARALLEL_ROAD_METRES = 18
JUNCTION_NODE_METRES = 35
CANDIDATE_GAP_METRES = 5
ROUTE_ONE_END_METRES = 374_320  # Freeway Bureau, mainline endpoint at 374K+320.
NATIONAL_ROUTE = re.compile(r'國(?:道)?\s*(\d+|[一二三四五六七八九十]+)\s*號?\s*([甲乙丙])?線?')
NATIONAL_REF = re.compile(r'(\d+)([甲乙丙])?')
PROVINCIAL_ROUTE = re.compile(r'臺\s*\d+[甲乙丙丁]?線')
MILEAGE_TOKEN = re.compile(r'(?<![\d.])(?P<km>\d+)(?:\.(?P<fraction>\d{1,3}))?K')
PLACE_SEPARATOR = re.compile(r'\s*(?:/|與)\s*')
ADDRESS_SCOPE = re.compile(rf'^({"|".join(SIX_CITIES)})([^\s/]{{1,5}}?區)')
ROAD_PARTS = re.compile(
    r'(?P<road>.+?(?:大道|路|街))(?P<section>\d+段)?'
    r'(?P<lane>\d+(?:之\d+)?巷)?(?:\d+(?:之\d+)?弄)?',
)
SHORT_ROAD_PART = re.compile(r'(?:\d+段|\d+(?:之\d+)?巷|\d+(?:之\d+)?弄)+')


def _distance_label(metres):
    km, remainder = divmod(metres, 1000)
    return f'{km} 公里 {remainder} 公尺' if remainder else f'{km} 公里'


def _metres(match):
    return int(match['km']) * 1000 + int((match['fraction'] or '').ljust(3, '0'))


def _display_mileage(label):
    return MILEAGE_TOKEN.sub(lambda match: _distance_label(_metres(match)), label)


@dataclass(frozen=True, slots=True)
class RoadWay:
    id: int
    name: str
    nodes: tuple[tuple[int, float, float], ...]
    limited_access: bool = False
    layer: str = '0'
    structure: bool = False
    national_route: str = ''


@dataclass(frozen=True, slots=True)
class Match:
    key: str = ''
    label: str = ''
    kind: str = ''
    distance_metres: float | None = None
    reason: str = ''
    evidence: str = ''
    mileage_label: str = ''


def _national_ref(match):
    number, branch = match.groups()
    return _format(number + '段')[:-1] + (branch or '')


def _national_group(ref, distance=None, *, evidence='', mileage_label=''):
    number, branch = NATIONAL_REF.fullmatch(ref).groups()
    label = f'國道 {number} 號' + (f'{branch}線' if branch else '')
    return Match(f'national-route:{ref}', label, 'highway', distance, evidence=evidence, mileage_label=mileage_label)


def _national_highway(location, *, mapped_ref=''):
    if '國' not in location or PLACE_SEPARATOR.search(location):
        return None
    _, parts = _source_parts(location)
    part = parts[0] if parts else ''
    city = next((name for name in SIX_CITIES if part.startswith(name)), '')
    part = part.removeprefix(city).lstrip()
    route = NATIONAL_ROUTE.match(part)
    if route is None:
        return None
    suffix = part[route.end():]
    if suffix.startswith('公里') or re.search(r'橋下|便道|涵洞', suffix):
        return None
    ref = _national_ref(route)
    if not NATIONAL_REF.fullmatch(ref):
        return None
    mileage, _ = _mileage(f'國道{ref}號 {suffix}', formatted=True)
    marker = MILEAGE_TOKEN.search(mileage or '')
    if not marker:
        return _national_group(ref, evidence='national_route') if mapped_ref == ref else None
    metres = _metres(marker)
    kaohsiung_interchange = location.startswith('高雄市') and '交流道' in suffix
    if ref == '1' and metres > ROUTE_ONE_END_METRES and not kaohsiung_interchange:
        return Match(label=_display_mileage(mileage), reason='highway_mileage_outside_route')
    return _national_group(ref, evidence='national_mileage', mileage_label=_distance_label(metres))


def _reported_location(row):
    return _format(getattr(row, 'location_raw', row.location))


def _source_parts(location):
    parts = PLACE_SEPARATOR.split(location)
    prefixes = {}
    for part in parts:
        scope = ADDRESS_SCOPE.match(part)
        if scope:
            prefixes[scope[2]] = scope[0]
    places = []
    for part in parts:
        for district, full_prefix in prefixes.items():
            if part.startswith(full_prefix):
                part = part.removeprefix(full_prefix).removeprefix(full_prefix)
                break
            if part.startswith(district):
                part = part.removeprefix(district)
                break
        part = re.sub(r'前\s*0(?:\.0+)?\s*公尺', '', part).strip()
        if part:
            places.append(part)
    return tuple(sorted(set(prefixes.values()))), places


def reported_district(location):
    districts, _ = _source_parts(_format(location))
    return districts[0] if len(districts) == 1 else None


def _source_road_name(part, districts):
    part = re.sub(r'^[\u4e00-\u9fff]{1,5}里(?=.+(?:大道|路|街))', '', part)
    part = re.sub(r'\s+', '', part)
    part = re.sub(r'(?:附近|對面|旁|[東西南北]側|前(?:\d+(?:\.\d+)?公尺)?)$', '', part)
    name = part.removesuffix('口')
    # Both spellings occur for the same street in Xinyi District.
    if districts == ('臺北市信義區',) and name in {'一號道路', '信義一號道路'}:
        return '信義一號道路'
    national = NATIONAL_ROUTE.fullmatch(name)
    if national:
        ref = _national_ref(national)
        route = NATIONAL_REF.fullmatch(ref)
        if route:
            return f'國道{route[1]}號{route[2] or ""}'
    if re.fullmatch(r'臺\d+[甲乙丙丁]?線|[^/()號]+(?:橋|橋頭|隧道|交流道|便道)', name):
        return name
    part = re.sub(r'臨?\d+(?:[-之]\d+)?號.*$', '', part)
    return _road_body(part, allow_junction_suffix=True)


def _source_names(parts, districts):
    names = [_source_road_name(part, districts) for part in parts]
    parents = [ROAD_PARTS.fullmatch(name) for name in names if name] if len(districts) <= 1 else []
    for index, (part, name) in enumerate(zip(parts, names)):
        part = part.removesuffix('口')
        if name or not SHORT_ROAD_PART.fullmatch(part):
            continue
        unit = re.search(r'[段巷弄]', part)[0]
        candidates = set()
        for parent in filter(None, parents):
            road, section, lane = parent.groups()
            if unit in {'巷', '弄'}:
                road += section or ''
            if unit == '弄':
                road += lane or ''
            expanded = _road_body(road + part)
            if expanded:
                candidates.add(expanded)
        if len(candidates) == 1:
            names[index] = candidates.pop()
    return tuple(sorted(set(names))) if all(names) else ()


@lru_cache(maxsize=100_000)
def _source_details(location):
    districts, parts = _source_parts(location)
    return districts, tuple(parts), _source_names(parts, districts)


def source_roads(location):
    """Read road names from an explicit address or junction description."""
    districts, _, names = _source_details(_format(location))
    return districts, names


def _source_group(districts, names, kind, distance, evidence):
    label = ' / '.join(names)
    key = f'source-{kind}:{"/".join(districts)}:{label}'
    return Match(key, label, kind, distance, evidence=evidence)


def _source_match(row, kind, distance=None):
    districts, names = source_roads(getattr(row, 'location_raw', row.location))
    valid = len(names) == 1 if kind != 'junction' else 2 <= len(names) <= 4
    if not districts or not valid:
        return None
    return _source_group(districts, names, kind, distance, 'source_road_names')


def _reported_match(location, position, candidate):
    districts, parts, names = _source_details(location)
    if not parts:
        return candidate
    if len(names) == 1:
        national = NATIONAL_ROUTE.fullmatch(names[0])
        if national:
            return _national_group(_national_ref(national), evidence='source_location')
    values = names or tuple(sorted({
        _display_mileage(mileage) if (mileage := _mileage(part, formatted=True)[0]) else part
        for part in parts
    }))
    if len(values) > 1 and position != '路段':
        kind = 'junction'
    elif position in INTERSECTION_TYPES:
        kind = 'intersection_unspecified'
    elif position == '交流道' or values[0].endswith('交流道'):
        kind = 'interchange'
    else:
        kind = 'road_segment' if names or position == '路段' else 'other'
    return _source_group(districts, values, kind, None, 'source_road_names' if names else 'source_location')


def _reported_road_mileage(location, position, mileage, candidate):
    districts, parts, _ = _source_details(location)
    routes = {name.replace(' ', '') for name in PROVINCIAL_ROUTE.findall(location)}
    if len(routes) == 1 and len(parts) == 1 and position != '交流道':
        match = _source_group(districts, tuple(routes), 'road_segment', None, 'source_road_names')
    else:
        match = _reported_match(location, position, candidate)
    return replace(match, mileage_label=_display_mileage(MILEAGE_TOKEN.search(mileage)[0]))


class Components:
    def __init__(self, ids):
        self.parents = {identifier: identifier for identifier in ids}

    def of(self, identifier):
        while self.parents[identifier] != identifier:
            parent = self.parents[identifier]
            self.parents[identifier] = self.parents[parent]
            identifier = parent
        return identifier

    def join(self, first, second):
        a, b = sorted((self.of(first), self.of(second)))
        self.parents[b] = a


def _join_nearby(components, groups, geometries, distance):
    for ids in groups.values():
        if len(ids) < 2:
            continue
        values = [geometries[identifier] for identifier in ids]
        tree = STRtree(values)
        for left, right in zip(*tree.query(values, predicate='dwithin', distance=distance)):
            if left < right:
                components.join(ids[left], ids[right])


def _xy(lon, lat):
    return lon * X_METRES, lat * Y_METRES


def _candidate_index(point, tree, ids, groups, radius, *, eligible=None):
    best = {}
    for index in tree.query(point, predicate='dwithin', distance=radius):
        identifier = ids[index]
        if eligible is not None and not eligible(identifier):
            continue
        distance = point.distance(tree.geometries[index])
        target = groups.of(identifier)
        candidate = (distance, identifier)
        if candidate < best.get(target, (float('inf'), identifier)):
            best[target] = candidate
    candidates = sorted(best.values())
    if not candidates:
        return None, None, ()
    distance, identifier = candidates[0]
    nearby = tuple(
        other for other_distance, other in candidates
        if other_distance - distance < CANDIDATE_GAP_METRES
    )
    return identifier, round(distance, 1), nearby


def _mentions_road(part, name):
    if name in part:
        return True
    base = re.sub(r'\d+段$', '', name)
    return base != name and re.search(re.escape(base) + r'(?!\s*\d+段)', part) is not None


class RoadNetwork:
    def __init__(self, ways, *, official_roads=()):
        self.ways = {}
        self.lines = {}
        position_at_node = {}
        ways_at_node = defaultdict(list)
        for way in ways:
            way = replace(way, name=_format(way.name))
            line = LineString([_xy(lon, lat) for _, lon, lat in way.nodes])
            if not line.length:
                continue
            self.ways[way.id] = way
            self.lines[way.id] = line
            for node, lon, lat in way.nodes:
                ways_at_node[node].append(way.id)
                position_at_node[node] = _xy(lon, lat)

        self.road_groups = Components(self.ways)
        # Resolve names before joining ways so two nearby structures with the
        # same bridge name cannot merge approaches belonging to different roads.
        self._join_named_approaches(ways_at_node)
        parallel_roads = defaultdict(list)
        same_name_at_node = defaultdict(list)
        for way in self.ways.values():
            if not way.name:
                continue
            parallel_roads[way.name, way.limited_access, way.layer].append(way.id)
            for node, _, _ in way.nodes:
                same_name_at_node[node, way.name, way.limited_access].append(way.id)

        for ids in same_name_at_node.values():
            for identifier in ids[1:]:
                self.road_groups.join(ids[0], identifier)
        _join_nearby(self.road_groups, parallel_roads, self.lines, PARALLEL_ROAD_METRES)
        self.road_ids = tuple(self.lines)
        self.road_tree = STRtree(list(self.lines.values()))

        roads_at_node = {
            node: {self.ways[identifier].name for identifier in ids
                   if self.ways[identifier].name and not self.ways[identifier].limited_access}
            for node, ids in ways_at_node.items()
        }
        self.junction_names = {
            node: tuple(sorted(names)) for node, names in roads_at_node.items() if len(names) >= 2
        }
        self.junction_points = {node: Point(position_at_node[node]) for node in self.junction_names}
        self.junctions_by_names = defaultdict(list)
        for node, names in self.junction_names.items():
            self.junctions_by_names[names].append(node)
        self.junction_groups = Components(self.junction_names)
        _join_nearby(self.junction_groups, self.junctions_by_names, self.junction_points, JUNCTION_NODE_METRES)
        self.junction_ids = tuple(self.junction_points)
        self.junction_tree = STRtree(list(self.junction_points.values()))
        official_lines = []
        self.official_names = []
        for district, name, line in official_roads:
            self.official_names.append((district, _format(name)))
            official_lines.append(transform(line, lambda points: points * [X_METRES, Y_METRES]))
        self.official_tree = STRtree(official_lines)

    def nearby_candidates(self, row, *, junction_radius, road_radius):
        if not row.coordinate_valid or row.longitude is None or row.latitude is None:
            return '', ''
        if not (isfinite(row.longitude) and isfinite(row.latitude)):
            return '', ''
        point = Point(_xy(row.longitude, row.latitude))
        _, _, roads = _candidate_index(point, self.road_tree, self.road_ids, self.road_groups, road_radius)
        _, _, junctions = _candidate_index(
            point, self.junction_tree, self.junction_ids, self.junction_groups, junction_radius,
        )
        road_text = '、'.join(
            f'{self.ways[way].name or "未命名道路"}（{point.distance(self.lines[way]):.1f} 公尺）'
            for way in roads
        )
        junction_text = '、'.join(
            f'{" / ".join(self.junction_names[node])}（{point.distance(self.junction_points[node]):.1f} 公尺）'
            for node in junctions
        )
        return road_text, junction_text

    def _join_named_approaches(self, ways_at_node):
        # A bridge or tunnel can have its own name within a continuous road.
        aliases = {}
        for way in self.ways.values():
            if not way.structure:
                continue
            approaches = []
            for node in (way.nodes[0][0], way.nodes[-1][0]):
                by_name = defaultdict(list)
                for identifier in ways_at_node[node]:
                    other = self.ways[identifier]
                    if not other.structure and other.name and other.limited_access == way.limited_access:
                        by_name[other.name].append(identifier)
                approaches.append(by_name)
            common_names = approaches[0].keys() & approaches[1].keys()
            if len(common_names) == 1:
                name = next(iter(common_names))
                for identifier in approaches[0][name] + approaches[1][name]:
                    self.road_groups.join(way.id, identifier)
                aliases[way.id] = name
        for identifier, name in aliases.items():
            self.ways[identifier] = replace(self.ways[identifier], name=name)

    def _road_group(self, way, distance):
        kind = 'road_segment'
        prefix = 'osm-road'
        if way.limited_access:
            if NATIONAL_REF.fullmatch(way.national_route):
                return _national_group(way.national_route, distance)
            kind = 'interchange' if way.name.endswith('交流道') else 'highway'
            prefix = f'osm-{kind}'
        return Match(f'{prefix}:{self.road_groups.of(way.id)}', way.name, kind, distance)

    def _choose_road(self, row, point, road_choices, radius, *, source_names):
        indices, distances = self.official_tree.query_nearest(point, max_distance=radius, return_distance=True)
        official = {
            (district, name) for district, name in (self.official_names[index] for index in indices)
            if not source_names or name in source_names
        }
        if len(official) == 1:
            district, name = official.pop()
            source = _source_group((district,), (name,), 'road_segment', round(float(distances[0]), 1), 'official_road_map')
            matching_way = next((self.ways[i] for i in road_choices if self.ways[i].name == source.label), None)
            if matching_way:
                distance = round(point.distance(self.lines[matching_way.id]), 1)
                return replace(self._road_group(matching_way, distance), evidence=source.evidence)
            return source
        way = self.ways[road_choices[0]]
        distance = round(point.distance(self.lines[way.id]), 1)
        if way.name or way.national_route:
            return replace(self._road_group(way, distance), evidence='nearest_road')
        return _reported_match(
            _reported_location(row), row.position_type_raw, Match(distance_metres=distance, reason='unnamed_road'),
        )

    def match(self, row, *, junction_radius, road_radius, expanded_road_radius=None):
        location = _reported_location(row)
        position = row.position_type_raw
        national_match = _national_highway(location)
        if national_match:
            return national_match
        _, parts, source_names = _source_details(location)
        reported = None
        if source_names and (len(source_names) == 1 or position != '路段'):
            reported = _reported_match(location, position, Match())
            if reported.kind != 'junction':
                return reported
        mileage, _ = _mileage(location, formatted=True)
        if mileage and len(parts) == 1 and PROVINCIAL_ROUTE.search(location):
            return _reported_road_mileage(location, position, mileage, Match())

        lon, lat = row.longitude, row.latitude
        if (
            not row.coordinate_valid or lon is None or lat is None
            or not (isfinite(lon) and isfinite(lat))
        ):
            if reported:
                return reported
            missing_coordinate = Match(reason='invalid_coordinate')
            return _reported_match(location, position, missing_coordinate)
        point = Point(_xy(lon, lat))

        if reported:
            candidates = self.junctions_by_names.get(source_names, ())
            if candidates:
                distance, node = min((point.distance(self.junction_points[node]), node) for node in candidates)
                if distance <= junction_radius:
                    # Keep the reported roads and reuse a physical junction key only for an exact match.
                    return replace(reported, key=f'osm-junction:{self.junction_groups.of(node)}', distance_metres=round(distance, 1))
            return reported

        road_filter = None
        if source_names:
            road_filter = lambda identifier: self.ways[identifier].name in source_names
        junction_filter = None
        if position != '路段' and len(parts) > 1:
            junction_filter = lambda node: all(
                any(_mentions_road(part, name) for name in self.junction_names[node]) for part in parts
            )
        way_id, road_distance, road_choices = _candidate_index(
            point, self.road_tree, self.road_ids, self.road_groups, road_radius, eligible=road_filter,
        )
        node, junction_distance, junction_choices = _candidate_index(
            point, self.junction_tree, self.junction_ids, self.junction_groups, junction_radius, eligible=junction_filter,
        )
        if node is None and junction_filter is not None:
            return _reported_match(location, position, Match(reason='junction_text_conflict'))
        expanded = False
        if node is None and way_id is None and expanded_road_radius and expanded_road_radius > road_radius:
            way_id, road_distance, road_choices = _candidate_index(
                point, self.road_tree, self.road_ids, self.road_groups, expanded_road_radius, eligible=road_filter,
            )
            expanded = way_id is not None
        way = self.ways.get(way_id)
        road_tie = len(road_choices) > 1
        if way and way.limited_access and junction_filter is None:
            if road_tie:
                return self._choose_road(row, point, road_choices, road_radius, source_names=source_names)
            if way.national_route and position in {'路段', '交流道'}:
                national_match = _national_highway(location, mapped_ref=way.national_route)
                if national_match:
                    return replace(national_match, distance_metres=road_distance)
            if not mileage:
                return _reported_match(location, position, Match(label=way.name, distance_metres=road_distance, reason='highway_mileage_unknown'))
            match = self._road_group(way, road_distance)
            if not match.label:
                return _reported_match(location, position, replace(match, reason='unnamed_road'))
            return replace(match, mileage_label=_display_mileage(MILEAGE_TOKEN.search(mileage)[0]))
        if node is not None and position != '路段':
            if road_tie and mileage:
                return self._choose_road(row, point, road_choices, road_radius, source_names=source_names)
            names = self.junction_names[node]
            match = Match(
                f'osm-junction:{self.junction_groups.of(node)}',
                ' / '.join(names), 'junction', junction_distance,
            )
            if len(names) > 4:
                return _reported_match(location, position, replace(match, reason='unsupported_junction'))
            if len(junction_choices) > 1:
                return replace(match, evidence='nearest_junction')
            if (
                not way or way.name not in names
                or any(self.ways[other].limited_access for other in road_choices)
            ):
                return _reported_match(location, position, replace(match, reason='junction_near_other_road'))
            return match
        if way is None:
            return _reported_match(location, position, Match(reason='no_nearby_road'))
        match = self._road_group(way, road_distance)
        if road_tie:
            radius = expanded_road_radius if expanded else road_radius
            return self._choose_road(row, point, road_choices, radius, source_names=source_names)
        if not way.name:
            return _reported_match(location, position, replace(match, reason='unnamed_road'))
        if position in INTERSECTION_TYPES:
            return replace(match, evidence='road_without_junction')
        if mileage:
            return _reported_road_mileage(location, position, mileage, replace(match, reason='highway_coordinate_conflict'))
        if expanded:
            return replace(match, evidence='expanded_road_radius')
        return match
