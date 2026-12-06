from types import SimpleNamespace
import unittest

import pandas as pd
from shapely.geometry import LineString

from utils.location_normalization import normalize_locations, summarize_hotspots
from utils.spatial_normalization import RoadNetwork, RoadWay, X_METRES, Y_METRES


def node(identifier, x, y):
    return identifier, 121 + x / X_METRES, 25 + y / Y_METRES


def accident(x, y, location, position='路段', **fields):
    _, lon, lat = node(0, x, y)
    values = dict(
        longitude=lon, latitude=lat, coordinate_valid=True,
        location=location, location_raw=location, position_type_raw=position,
    )
    return SimpleNamespace(**(values | fields))


def locate(network, row):
    return network.match(row, junction_radius=25, road_radius=25)


class SpatialNormalizationTests(unittest.TestCase):
    def test_ranks_only_new_groups_and_counts_review_cases_separately(self):
        network = RoadNetwork([RoadWay(1, '甲路', (node(1, -100, 0), node(2, 100, 0)))])
        near = accident(0, 0, '甲路39號前0.0公尺', hotspot_key='old-1', hotspot_label='甲路39號')
        far = accident(400, 400, '國道1號 374K+321', coordinate_valid=False, hotspot_key='old-2', hotspot_label='乙路')
        cases = pd.DataFrame([
            dict(vars(near), accident_id='a', city='臺北市', deaths=0, injuries=1),
            dict(vars(far), accident_id='b', city='臺北市', deaths=1, injuries=2),
        ])
        results = normalize_locations(cases, network)
        after, summary = summarize_hotspots(results)
        self.assertEqual(after['hotspot_key'].tolist(), ['source-road_segment::甲路'])
        self.assertEqual(after['hotspot_label'].tolist(), ['甲路'])
        self.assertEqual(results.loc[1, 'hotspot_key'], '')
        self.assertEqual(results.loc[1, 'hotspot_review_reason'], 'highway_mileage_outside_route')
        self.assertEqual(summary['located_text_cases'], 1)
        self.assertEqual(summary['review_cases'], 1)

    def test_same_road_means_one_group_and_shows_only_the_road(self):
        network = RoadNetwork([
            RoadWay(1, '甲路二段', (node(1, -150, 0), node(2, 0, 0))),
            RoadWay(2, '甲路2段', (node(2, 0, 0), node(3, 150, 0))),
        ])
        first = locate(network, accident(-80, 0, '甲路二段39號前0.0公尺'))
        second = locate(network, accident(85, 0, '甲路2段58號'))
        self.assertEqual(first.key, second.key)
        self.assertEqual((first.label, second.label), ('甲路2段', '甲路2段'))
        self.assertFalse(first.reason or second.reason)

    def test_groups_same_road_in_one_district_across_separate_map_ways(self):
        network = RoadNetwork([
            RoadWay(1, '甲路', (node(1, 0, 0), node(2, 50, 0))),
            RoadWay(2, '甲路', (node(3, 100, 0), node(4, 150, 0))),
            RoadWay(3, '甲路', (node(5, 200, 0), node(6, 250, 0))),
        ])
        rows = [
            accident(25, 0, '臺北市大安區甲路7號', accident_id='a'),
            accident(125, 0, '臺北市大安區甲路32號', accident_id='b'),
            accident(225, 0, '臺北市中山區甲路50號', accident_id='c'),
        ]
        cases = pd.DataFrame([
            dict(vars(row), city='臺北市', hotspot_key=f'old-{row.accident_id}', deaths=0, injuries=1)
            for row in rows
        ])
        after, _ = summarize_hotspots(normalize_locations(cases, network))
        self.assertEqual(after['accidents'].tolist(), [2, 1])

    def test_same_named_streets_in_different_districts_do_not_merge_at_one_coordinate(self):
        network = RoadNetwork([RoadWay(1, '中正路', (node(1, -100, 0), node(2, 100, 0)))])
        cases = pd.DataFrame([
            dict(vars(accident(0, 0, f'新北市{district}中正路7號')), accident_id=district, city='新北市', deaths=0, injuries=1)
            for district in ['新莊區', '中和區']
        ])
        table, _ = summarize_hotspots(normalize_locations(cases, network))
        self.assertEqual(set(table['hotspot_label']), {'新莊區中正路', '中和區中正路'})
        self.assertEqual(table['accidents'].tolist(), [1, 1])

    def test_named_tunnel_joins_the_same_road_on_either_side(self):
        network = RoadNetwork([
            RoadWay(1, '甲路', (node(1, -200, 0), node(2, -50, 0))),
            RoadWay(2, '甲隧道', (node(2, -50, 0), node(3, 50, 0)), layer='-1', structure=True),
            RoadWay(3, '甲路', (node(3, 50, 0), node(4, 200, 0))),
            RoadWay(4, '甲路', (node(5, 400, 0), node(6, 600, 0))),
        ])
        for x in (-100, -50, 0, 50, 100):
            with self.subTest(x=x):
                match = locate(network, accident(x, 0, '某公園旁'))
                self.assertEqual((match.key, match.label, match.reason), ('osm-road:1', '甲路', ''))
        self.assertEqual(locate(network, accident(500, 0, '某公園旁')).key, 'osm-road:4')

    def test_parallel_structures_with_same_bridge_name_keep_distinct_approaches(self):
        network = RoadNetwork([
            RoadWay(1, '甲路', (node(1, -100, 0), node(2, -30, 0))),
            RoadWay(2, '同名橋', (node(2, -30, 0), node(3, 30, 0)), structure=True),
            RoadWay(3, '甲路', (node(3, 30, 0), node(4, 100, 0))),
            RoadWay(4, '乙路', (node(5, -100, 10), node(6, -30, 10))),
            RoadWay(5, '同名橋', (node(6, -30, 10), node(7, 30, 10)), structure=True),
            RoadWay(6, '乙路', (node(7, 30, 10), node(8, 100, 10))),
        ])
        first = locate(network, accident(0, 0, '某公園旁'))
        second = locate(network, accident(0, 10, '某公園旁'))
        self.assertEqual((first.label, second.label), ('甲路', '乙路'))
        self.assertNotEqual(first.key, second.key)

    def test_junction_uses_a_stable_order_for_two_three_and_four_roads(self):
        road_names = ('大路', '中路', '南路', '北路')
        endpoints = ((100, 0), (0, 100), (-100, 0), (0, -100))
        for count in (2, 3, 4):
            with self.subTest(roads=count):
                names = road_names[:count]
                network = RoadNetwork([
                    RoadWay(i, name, (node(99, 0, 0), node(i, x, y)))
                    for i, (name, (x, y)) in enumerate(zip(names, endpoints), start=1)
                ])
                forward = locate(network, accident(1, 1, '/'.join(names), '交叉路口'))
                reversed_order = locate(network, accident(1, 1, '與'.join(reversed(names)) + '口', '交叉路口'))
                self.assertEqual(forward, reversed_order)
                self.assertEqual(forward.kind, 'junction')
                self.assertEqual(forward.label, ' / '.join(sorted(names)))
                self.assertFalse(forward.reason)

    def test_a_grade_separated_crossing_does_not_create_a_junction(self):
        ways = [
            RoadWay(1, '平面路', (node(1, -100, 0), node(2, 100, 0))),
            RoadWay(2, '高架路', (node(3, 0, -100), node(4, 0, 100)), True, '1'),
        ]
        network = RoadNetwork(ways)
        result = locate(network, accident(2, 0, '某公園旁'))
        self.assertEqual(network.junction_ids, ())
        self.assertEqual((result.label, result.kind, result.evidence), ('平面路', 'road_segment', 'nearest_road'))

    def test_highway_uses_one_route_group_and_preserves_each_mileage(self):
        network = RoadNetwork([
            RoadWay(1, '高速公路', (node(1, -100, 0), node(2, 100, 0)), True, national_route='1'),
        ])
        rows = [
            accident(0, 0, f'國道1號 {text}', hotspot_key='unused-old-key', hotspot_label='不用這個舊標籤')
            for text in ('33公里400公尺', '33.7K', '74K+864', '374K+320', '374K+321')
        ]
        results = [locate(network, row) for row in rows]
        self.assertEqual([match.key for match in results[:4]], ['national-route:1'] * 4)
        self.assertEqual([match.label for match in results[:4]], ['國道 1 號'] * 4)
        self.assertEqual(
            [result.mileage_label for result in results[:4]],
            ['33 公里 400 公尺', '33 公里 700 公尺', '74 公里 864 公尺', '374 公里 320 公尺'],
        )
        self.assertEqual(results[-1].reason, 'highway_mileage_outside_route')
        self.assertEqual(locate(network, accident(0, 0, '國道1號北向路肩')).key, 'national-route:1')
        city_only = locate(network, accident(0, 0, '高雄市國道1號360公里200.0公尺處南側向外側'))
        self.assertEqual((city_only.key, city_only.mileage_label), ('national-route:1', '360 公里 200 公尺'))
        junction = locate(network, accident(0, 0, '甲路 / 國道1號', '交叉路口'))
        self.assertEqual((junction.label, junction.kind), ('國道1號 / 甲路', 'junction'))
        exit_site = locate(network, accident(0, 0, '成功交流道前0.0公尺'))
        self.assertEqual((exit_site.label, exit_site.kind), ('成功交流道', 'interchange'))

    def test_provincial_road_mileage_can_refer_to_an_ordinary_road_segment(self):
        network = RoadNetwork([RoadWay(1, '甲路', (node(1, -100, 0), node(2, 100, 0)))])
        first = locate(network, accident(0, 0, '臺南市玉井區台20線28公里800.0公尺處西側'))
        second = locate(network, accident(25, 0, '臺南市玉井區台20線29.2K附近'))
        self.assertEqual(first.key, second.key)
        self.assertEqual((first.label, first.kind, first.reason), ('臺20線', 'road_segment', ''))
        self.assertEqual((first.mileage_label, second.mileage_label), ('28 公里 800 公尺', '29 公里 200 公尺'))

    def test_police_road_stays_a_road_near_intersection(self):
        network = RoadNetwork([
            RoadWay(1, '甲路', (node(1, -100, 0), node(99, 0, 0), node(2, 100, 0))),
            RoadWay(2, '乙路', (node(99, 0, 0), node(3, 0, 100))),
        ])
        for x in (0, 8):
            match = locate(network, accident(x, 0, '臺北市大安區甲路38號前0.0公尺'))
            self.assertEqual((match.kind, match.label, match.evidence), ('road_segment', '甲路', 'source_road_names'))
        closest = locate(network, accident(2, 0, '某公園旁'))
        self.assertEqual((closest.label, closest.kind, closest.evidence), ('甲路', 'road_segment', 'nearest_road'))

    def test_expanded_radius_and_source_fallbacks(self):
        network = RoadNetwork([
            RoadWay(1, '甲路', (node(1, -100, 0), node(99, 0, 0), node(2, 100, 0))),
            RoadWay(2, '乙路', (node(99, 0, 0), node(3, 0, 100))),
            RoadWay(3, '', (node(4, -100, 120), node(5, 100, 120))),
        ])
        first = locate(network, accident(3, 4, '臺北市大安區丙路與大安區丁路口', '交叉路口'))
        second = locate(network, accident(3, 4, '大安區丁路口 / 臺北市大安區丙路', '交叉路口'))
        self.assertEqual(first.key, second.key)
        self.assertEqual((first.label, first.evidence), ('丁路 / 丙路', 'source_road_names'))
        unnamed = locate(network, accident(100, 120, '臺北市大安區戊路72號前0.0公尺'))
        self.assertEqual((unnamed.label, unnamed.evidence), ('戊路', 'source_road_names'))
        expanded = network.match(
            accident(80, 35, '某公園旁'), junction_radius=25, road_radius=25, expanded_road_radius=50,
        )
        self.assertEqual((expanded.label, expanded.evidence), ('甲路', 'expanded_road_radius'))
        expanded_conflict = network.match(
            accident(80, 35, '臺北市大安區甲路228巷7號'), junction_radius=25, road_radius=25, expanded_road_radius=50,
        )
        self.assertEqual((expanded_conflict.label, expanded_conflict.evidence), ('甲路228巷', 'source_road_names'))

    def test_source_fallback_and_unusable_coordinate(self):
        ways = [
            RoadWay(1, '甲路', (node(1, -100, 0), node(99, 0, 0), node(2, 100, 0))),
            RoadWay(2, '乙路', (node(99, 0, 0), node(3, 0, 100))),
        ]
        network = RoadNetwork(ways)
        at_junction = accident(0, 0, '別路與另一條路口', '交叉路口')
        source = locate(network, at_junction)
        self.assertEqual((source.label, source.kind, source.evidence), ('別路 / 另一條路', 'junction', 'source_road_names'))
        far = locate(network, accident(400, 400, '甲路附近'))
        self.assertEqual((far.label, far.kind, far.evidence), ('甲路', 'road_segment', 'source_road_names'))
        invalid = accident(0, 0, '某公園旁', longitude=None)
        fallback = locate(network, invalid)
        self.assertEqual((fallback.label, fallback.evidence, fallback.reason), ('某公園旁', 'source_location', ''))

    def test_reported_junctions_preserve_original_roads_and_expand_a_short_lane(self):
        network = RoadNetwork([
            RoadWay(1, '甲路', (node(99, 0, 0), node(1, 100, 0))),
            RoadWay(2, '乙路', (node(99, 0, 0), node(2, 0, 100))),
        ])
        samples = (
            ('臺北市內湖區東湖路 / 臺北市內湖區東湖路', '東湖路', 'intersection_unspecified'),
            ('臺南市安南區長和路四段與256巷口', '長和路4段 / 長和路4段256巷', 'junction'),
            ('臺北市信義區松壽路 / 臺北市信義區一號道路', '信義一號道路 / 松壽路', 'junction'),
            ('臺北市內湖區民權大橋 / 臺北市內湖區行愛路', '民權大橋 / 行愛路', 'junction'),
            ('臺南市安定區台19線與環福街20巷口', '環福街20巷 / 臺19線', 'junction'),
        )
        for raw, label, kind in samples:
            with self.subTest(raw=raw):
                result = locate(network, accident(0, 0, '甲路/乙路', '交叉路口', location_raw=raw))
                self.assertEqual((result.label, result.kind, result.reason), (label, kind, ''))
        forward = locate(network, accident(0, 0, samples[2][0], '交叉路口'))
        backward = locate(network, accident(0, 0, '臺北市信義區信義一號道路與松壽路口', '交叉路口'))
        self.assertEqual(forward.key, backward.key)

    def test_multiple_roads_use_reported_road_then_official_centerline_then_distance(self):
        ways = [
            RoadWay(1, '甲路', (node(1, -100, 0), node(2, 100, 0))),
            RoadWay(2, '乙路', (node(3, -100, 3), node(4, 100, 3))),
        ]
        line = LineString([(lon, lat) for _, lon, lat in ways[1].nodes])
        with_official = RoadNetwork(ways, official_roads=[('臺中市西區', '乙路', line)])
        without_official = RoadNetwork(ways)
        original = accident(0, 0, '臺中市西區甲路7號')
        official = locate(with_official, accident(0, 0, '某公園旁'))
        reported = locate(with_official, original)
        closest = locate(without_official, accident(0, 0, '某公園旁'))
        self.assertEqual((official.label, official.evidence), ('乙路', 'official_road_map'))
        self.assertEqual((reported.label, reported.evidence), ('甲路', 'source_road_names'))
        self.assertEqual((closest.label, closest.evidence), ('甲路', 'nearest_road'))

    def test_police_junction_uses_source_when_nearby_road_matches_neither_name(self):
        network = RoadNetwork([RoadWay(1, '甲路', (node(1, -100, 0), node(2, 100, 0)))])
        on_road = locate(network, accident(0, 0, '臺北市大安區甲路7號', '交叉路口'))
        self.assertEqual((on_road.label, on_road.kind), ('甲路', 'intersection_unspecified'))
        matching_pair = locate(network, accident(0, 0, '臺北市大安區甲路與丙路口', '交叉路口'))
        self.assertEqual((matching_pair.label, matching_pair.kind), ('丙路 / 甲路', 'junction'))
        conflict = locate(network, accident(0, 0, '臺北市大安區乙路與丙路口', '交叉路口'))
        self.assertEqual((conflict.label, conflict.kind, conflict.evidence), ('丙路 / 乙路', 'junction', 'source_road_names'))
        self.assertFalse(conflict.reason)

    def test_multiple_junctions_choose_the_one_with_the_reported_road_names(self):
        network = RoadNetwork([
            RoadWay(1, '甲路', (node(1, -100, 0), node(8, 0, 0), node(9, 12, 0), node(2, 100, 0))),
            RoadWay(2, '乙路', (node(8, 0, 0), node(3, 0, 100))),
            RoadWay(3, '丙路', (node(9, 12, 0), node(4, 12, 100))),
        ])
        junction = locate(network, accident(7, 0, '臺北市大安區甲路與乙路口', '交叉路口'))
        road = locate(network, accident(7, 0, '臺北市大安區甲路'))
        self.assertEqual((junction.key, junction.evidence), ('osm-junction:8', 'source_road_names'))
        self.assertEqual((road.label, road.kind), ('甲路', 'road_segment'))


if __name__ == '__main__':
    unittest.main()
