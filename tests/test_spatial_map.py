import json
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest


ROOT = Path(__file__).resolve().parents[1]
CASES = [
    ("a", 1, True, 25.03, 121.564, "road", "忠孝東路", 0, 2),
    ("b", 2, True, 25.031, 121.565, "road", "忠孝東路", 0, 4),
    ("c", 1, True, 25.03, 119.30, "outside", "界外座標地點", 0, 3),
    ("d", 3, False, None, None, "unlocated", "缺座標地點", 1, 1),
    ("e", None, True, 25.05, 121.56, "", "", 0, 1),
]


def make_accidents(rows):
    accidents = pd.DataFrame(
        rows,
        columns=[
            "accident_id", "hour", "coordinate_valid", "latitude",
            "longitude", "hotspot_key", "hotspot_label", "deaths", "injuries",
        ],
    )
    accidents["year"] = 2025
    accidents["city"] = "臺北市"
    accidents["accident_type"] = accidents["deaths"].gt(0).map({
        True: "A1", False: "A2",
    })
    accidents["date"] = pd.Timestamp("2025-01-01")
    accidents["hour"] = accidents["hour"].astype("Int8")
    accidents["datetime"] = accidents["date"] + pd.to_timedelta(
        accidents["hour"], unit="h"
    )
    accidents["location"] = accidents["hotspot_label"]
    accidents["main_cause"] = "其他"
    accidents["hotspot_kind"] = "road_segment"
    accidents["position_type_raw"] = "路段"
    return accidents


class SpatialMapTests(unittest.TestCase):
    def open_page(self, rows=CASES):
        accidents = rows if isinstance(rows, pd.DataFrame) else make_accidents(rows)
        accident_ids = accidents["accident_id"].tolist()
        participants = pd.DataFrame({
            "accident_id": accident_ids + accident_ids[:1],
        })
        loader = patch(
            "utils.data_loader.load_data",
            return_value=(accidents, participants, True),
        )
        loader.start()
        self.addCleanup(loader.stop)
        app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
        app.switch_page("pages/3_map.py").run()
        self.assert_page_ok(app)
        return app

    def assert_page_ok(self, app):
        self.assertFalse(app.exception)
        self.assertFalse(app.error)

    def map_data(self, app):
        maps = app.get("deck_gl_json_chart")
        self.assertEqual(len(maps), 1)
        return json.loads(maps[0].proto.json)["layers"][0]["data"]

    def test_hours_share_one_scope_and_count_accidents_once(self):
        app = self.open_page()
        self.assertEqual([item.value for item in app.metric], ["5", "3", "2"])
        self.assertEqual(len(self.map_data(app)), 3)
        self.assertEqual(int(app.dataframe[0].value["事故件數"].sum()), 4)
        self.assertNotIn("警方位置大類", app.dataframe[0].value)
        self.assertNotIn("熱點類型", app.dataframe[0].value)
        self.assertTrue(any("缺少地點 1 件" in item.value for item in app.caption))

        app.slider(key="spatial_hours").set_value((1, 1)).run()
        self.assert_page_ok(app)
        self.assertEqual([item.value for item in app.metric], ["2", "1", "1"])
        self.assertEqual(
            [point["longitude"] for point in self.map_data(app)], [121.564]
        )
        table = app.dataframe[0].value.set_index("地點")
        self.assertEqual(
            table["事故件數"].to_dict(), {"忠孝東路": 1, "界外座標地點": 1}
        )
        self.assertEqual(int(table.loc["忠孝東路", "受傷人數"]), 2)

    def test_unlocatable_accident_still_appears_in_ranking(self):
        app = self.open_page()
        app.slider(key="spatial_hours").set_value((3, 3)).run()
        self.assert_page_ok(app)
        self.assertEqual([item.value for item in app.metric], ["1", "0", "1"])
        self.assertFalse(app.get("deck_gl_json_chart"))
        self.assertEqual(app.dataframe[0].value["地點"].tolist(), ["缺座標地點"])

    def test_sort_runs_before_top_n(self):
        rows = [
            (
                f"{site}-{case}", 1, False, None, None, f"site-{site}",
                f"一般地點 {site}", 0, site + 1,
            )
            for site in range(11)
            for case in range(2)
        ]
        rows.append(("injury", 1, False, None, None, "i", "受傷最多地點", 0, 100))
        rows.append(("death", 1, False, None, None, "d", "死亡最多地點", 3, 0))
        app = self.open_page(rows)
        self.assertEqual(len(app.dataframe[0].value), 13)

        app.selectbox(key="spatial_hotspot_top_n").set_value(10).run()
        self.assert_page_ok(app)
        self.assertEqual(len(app.dataframe[0].value), 10)
        self.assertEqual(set(app.dataframe[0].value["事故件數"]), {2})

        app.selectbox(key="spatial_hotspot_sort").set_value("injuries").run()
        self.assert_page_ok(app)
        injuries = app.dataframe[0].value
        self.assertEqual(len(injuries), 10)
        self.assertEqual(injuries.iloc[0]["地點"], "受傷最多地點")
        self.assertTrue(injuries["受傷人數"].is_monotonic_decreasing)

        app.selectbox(key="spatial_hotspot_sort").set_value("deaths").run()
        self.assert_page_ok(app)
        self.assertEqual(app.dataframe[0].value.iloc[0]["地點"], "死亡最多地點")

    def test_empty_filter_keeps_counts_and_explains_empty_results(self):
        app = self.open_page()
        app.multiselect(key="sb_years").set_value([]).run()
        self.assert_page_ok(app)
        self.assertEqual([item.value for item in app.metric], ["0", "0", "0"])
        self.assertFalse(app.get("deck_gl_json_chart"))
        self.assertFalse(app.dataframe)
        self.assertTrue(any("沒有可供排行的地點" in item.value for item in app.info))

    def test_grid_totals_match_locatable_accidents(self):
        with patch("components.spatial_map.POINT_MAP_LIMIT", 2):
            app = self.open_page()
        counts = [cell["accident_count"] for cell in self.map_data(app)]
        self.assertEqual(sorted(counts), [1, 2])
        self.assertEqual(sum(counts), int(app.metric[1].value))

    def test_mileage_shows_in_kilometres_and_metres_on_the_map(self):
        cases = make_accidents(CASES[:1]).assign(
            location="臺北市內湖區國道1號 33.4K",
            hotspot_label="國道 1 號",
            hotspot_mileage_label="33 公里 400 公尺",
        )
        app = self.open_page(cases)
        self.assertEqual(self.map_data(app)[0]["tooltip_location"], "國道 1 號 33 公里 400 公尺")
        self.assertEqual(app.dataframe[0].value["地點"].tolist(), ["國道 1 號"])

    def test_legacy_pack_keeps_the_map_and_prompts_for_current_hotspot_groups(self):
        cases = make_accidents(CASES)
        cases.attrs["metadata"] = {"location_normalization": {"version": "hotspot-v1"}}
        app = self.open_page(cases)
        self.assertEqual(len(self.map_data(app)), 3)
        self.assertFalse(app.dataframe)
        self.assertTrue(any("更新資料的地點分組" in item.value for item in app.info))


if __name__ == "__main__":
    unittest.main()
