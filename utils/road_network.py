"""Load the offline road sources used to build the six-city hotspot groups."""
from hashlib import file_digest
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import shapefile
from shapely.geometry import shape

from utils.cleaning import SIX_CITIES
from utils.location_normalization import EXPANDED_ROAD_RADIUS, JUNCTION_RADIUS, ROAD_RADIUS, VERSION
from utils.spatial_normalization import RoadNetwork, RoadWay


COUNTY_BOUNDARIES = Path(__file__).resolve().parents[1] / 'data/boundaries/taiwan_land.zip'
ROAD_TYPES = {
    'motorway', 'trunk', 'primary', 'secondary', 'tertiary', 'unclassified',
    'residential', 'service', 'living_street', 'road', 'track',
    'motorway_link', 'trunk_link', 'primary_link', 'secondary_link', 'tertiary_link',
}


def add_road_arguments(parser):
    parser.add_argument('--osm', type=Path, action='append', required=True, help='Local Taiwan OSM PBF or XML road extract')
    parser.add_argument('--official-roads', type=Path, help='Optional WGS84 GeoJSON road lines with name and district properties')


def _six_city_bounds():
    with ZipFile(COUNTY_BOUNDARIES) as archive:
        base = next(name.removesuffix('.shp') for name in archive.namelist() if name.endswith('.shp'))
        with shapefile.Reader(
            shp=BytesIO(archive.read(base + '.shp')),
            dbf=BytesIO(archive.read(base + '.dbf')),
            encoding='utf-8',
        ) as counties:
            bounds = {
                item.record['COUNTYNAME']: item.shape.bbox
                for item in counties.iterShapeRecords(fields=['COUNTYNAME'])
                if item.record['COUNTYNAME'] in SIX_CITIES
            }
    if set(bounds) != set(SIX_CITIES):
        raise ValueError('The boundary file must include all six cities')
    return tuple(bounds.values())


def _load_ways(paths, bounds):
    import osmium

    ways = {}
    for path in paths:
        processor = osmium.FileProcessor(path).with_locations()
        processor.with_filter(osmium.filter.EntityFilter(osmium.osm.WAY))
        processor.with_filter(osmium.filter.KeyFilter('highway'))
        for item in processor:
            highway = item.tags['highway']
            if highway not in ROAD_TYPES or item.tags.get('area') == 'yes':
                continue
            nodes = tuple((node.ref, node.lon, node.lat) for node in item.nodes if node.location.valid())
            if len(nodes) < 2 or len(nodes) != len(item.nodes):
                continue
            _, longitudes, latitudes = zip(*nodes)
            west, east = min(longitudes), max(longitudes)
            south, north = min(latitudes), max(latitudes)
            if not any(
                west <= right + .001 and east >= left - .001
                and south <= upper + .001 and north >= lower - .001
                for left, lower, right, upper in bounds
            ):
                continue
            name = item.tags.get('name:zh-Hant') or item.tags.get('name', '')
            limited_access = highway in {'motorway', 'motorway_link'} or item.tags.get('motorroad') == 'yes'
            layer = item.tags.get('layer', '0')
            structure = any(item.tags.get(tag, 'no') != 'no' for tag in ('bridge', 'tunnel'))
            route = item.tags.get('ref', '') if highway in {'motorway', 'motorway_link'} else ''
            ways[item.id] = RoadWay(item.id, name, nodes, limited_access, layer, structure, route)
    if not ways:
        raise ValueError('The extract has no roads in the six-city matching area')
    return ways.values()


def _load_official_roads(path):
    if path is None:
        return [], None
    layer = json.loads(path.read_text(encoding='utf-8-sig'))
    if layer.get('type') != 'FeatureCollection':
        raise ValueError('Official roads must be a WGS84 GeoJSON FeatureCollection')
    roads = []
    for feature in layer['features']:
        properties = feature['properties']
        name, district = properties['name'], properties['district']
        line = shape(feature['geometry'])
        if not name or not district or line.is_empty or line.geom_type not in {'LineString', 'MultiLineString'}:
            raise ValueError('Each official road needs a district, a name, and a line geometry')
        west, south, east, north = line.bounds
        if not (-180 <= west <= east <= 180 and -90 <= south <= north <= 90):
            raise ValueError('Official road coordinates must be longitude and latitude')
        roads.append((district, name, line))
    return roads, layer.get('source')


def _input_info(path):
    with path.open('rb') as stream:
        checksum = file_digest(stream, 'sha256').hexdigest()
    return {'filename': path.name, 'sha256': checksum}


def load_road_network(osm_paths, official_path=None):
    print('Loading offline road network for the six cities…', flush=True)
    ways = _load_ways(osm_paths, _six_city_bounds())
    official_roads, official_source = _load_official_roads(official_path)
    network = RoadNetwork(ways, official_roads=official_roads)
    print(f'Indexed {len(network.ways):,} roads and {len(network.junction_ids):,} junction nodes', flush=True)
    return network, {
        'version': VERSION,
        'osm_inputs': [_input_info(path) for path in osm_paths],
        'official_roads': {
            **_input_info(official_path), 'source': official_source, 'lines': len(official_roads),
        } if official_path else None,
        'junction_radius_metres': JUNCTION_RADIUS,
        'road_radius_metres': ROAD_RADIUS,
        'expanded_road_radius_metres': EXPANDED_ROAD_RADIUS,
        'road_ways': len(network.ways),
        'junction_nodes': len(network.junction_ids),
        'attribution': '© OpenStreetMap contributors, https://www.openstreetmap.org/copyright',
    }
