import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from components.time_patterns import (
    WEEKDAYS, build_heatmap_chart, coverage_gaps, select_vehicle_accidents,
    summarize_heatmap,
)


def fixtures():
    accidents = pd.DataFrame({
        "accident_id": ["A", "B", "C", "D", "E"],
        "year": [2024, 2025, 2025, 2025, 2025],
        "city": ["臺北市", "臺北市", "臺南市", "臺北市", "臺北市"],
        "accident_type": ["A2", "A2", "A1", "A2", "A2"],
        "deaths": [0, 0, 1, 0, 0], "injuries": [1, 1, 0, 1, 1],
        "weekday": pd.Series([0, 0, 6, pd.NA, 5], dtype="Int8"),
        "hour": pd.Series([0, 0, 23, 10, pd.NA], dtype="Int8"),
        "date_valid": [True, True, True, False, True],
        "time_valid": [True, True, True, True, False],
        "datetime_valid": [True, True, True, False, False],
    })
    participants = pd.DataFrame({
        "accident_id": ["A", "A", "A", "B", "C", "D", "E"],
        "vehicle_type": ["機車", "機車", "小客車", "小客車", "機車", "機車", "機車"],
        "age": [25, 30, 40, 50, 60, 20, 35],
    })
    return accidents, participants


class HeatmapTests(unittest.TestCase):
    def test_all_weekday_hour_pairs_are_counted_in_the_correct_cell(self):
        # 每個星期、小時各一案，可偵測漏格、座標交換或錯誤排序。
        accidents = pd.DataFrame([
            {"accident_id": f"{day}-{hour}", "weekday": day, "hour": hour,
             "date_valid": True, "time_valid": True}
            for day in range(7) for hour in range(24)
        ])
        original = accidents.copy(deep=True)
        summary, counts = summarize_heatmap(accidents)
        self.assertEqual(counts, {"total_cases": 168, "valid_time_cases": 168, "excluded_time_cases": 0})
        self.assertEqual(summary[["weekday", "hour"]].values.tolist(),
                         [[day, hour] for day in range(7) for hour in range(24)])
        self.assertTrue(summary["cases"].eq(1).all())
        self.assertEqual(summary.iloc[0]["hour_label"], "00:00–01:00")
        self.assertEqual(summary.iloc[-1]["hour_label"], "23:00–24:00")
        pd.testing.assert_frame_equal(accidents, original)

    def test_validity_flags_override_in_range_weekday_and_hour(self):
        # 即使星期、小時仍有數值，也必須遵守清理後的有效性標記。
        accidents = pd.DataFrame({
            "accident_id": list("abcdefgh"), "weekday": [0]*8, "hour": [0]*8,
            "date_valid": pd.Series([True, False, True, True, pd.NA, True, True, True], dtype="boolean"),
            "time_valid": pd.Series([True, True, False, True, True, pd.NA, True, True], dtype="boolean"),
            "datetime_valid": pd.Series([True, True, True, False, True, True, pd.NA, True], dtype="boolean"),
        })
        summary, counts = summarize_heatmap(accidents)
        self.assertEqual(counts, {"total_cases": 8, "valid_time_cases": 2, "excluded_time_cases": 6})
        self.assertEqual(int(summary["cases"].sum()), 2)

        # 合法資料只提供 date_valid/time_valid 時，仍可直接使用事故表。
        summary, counts = summarize_heatmap(accidents.drop(columns="datetime_valid"))
        self.assertEqual(counts["valid_time_cases"], 4)
        self.assertEqual(int(summary["cases"].sum()), 4)

    def test_grid_totals_zero_cells_and_midnight(self):
        accidents, _ = fixtures()
        original = accidents.copy(deep=True)
        # 重複輸入同案也不應提高格子件數。
        summary, counts = summarize_heatmap(pd.concat([accidents, accidents.iloc[:1]]))
        self.assertEqual(counts, {"total_cases": 5, "valid_time_cases": 3, "excluded_time_cases": 2})
        self.assertEqual(len(summary), 168)
        self.assertEqual(int(summary["cases"].sum()), 3)
        cells = summary.set_index(["weekday", "hour"])["cases"]
        self.assertEqual(cells.loc[(0, 0)], 2)
        self.assertEqual(cells.loc[(6, 23)], 1)
        self.assertEqual(cells.loc[(0, 1)], 0)
        self.assertEqual(summary["weekday_label"].drop_duplicates().tolist(), WEEKDAYS)
        pd.testing.assert_frame_equal(accidents, original)

    def test_validity_flags_bounds_and_noninteger_values(self):
        frame = pd.DataFrame({
            "accident_id": list("abcdefghij"),
            "weekday": [0, 0, 7, 1.5, 1, 1, 1, 1, 1, None],
            "hour": [0, 23, 1, 1, 24, -1, 2.5, "bad", 10, 10],
            "date_valid": pd.Series([True]*9+[pd.NA], dtype="boolean"),
            "time_valid": [True]*10,
            "datetime_valid": [True]*8+[False, True],
        })
        summary, counts = summarize_heatmap(frame)
        self.assertEqual(counts["valid_time_cases"], 2)
        self.assertEqual(counts["excluded_time_cases"], 8)
        self.assertEqual(int(summary["cases"].sum()), 2)

    def test_vehicle_union_is_not_participant_count(self):
        accidents, participants = fixtures()
        for vehicles, expected in [(["機車"], 4), (["小客車"], 2), (["機車", "小客車"], 5), ([], 0)]:
            with self.subTest(vehicles=vehicles):
                result = select_vehicle_accidents(accidents, participants, vehicles)
                self.assertEqual(len(result), expected)
                self.assertTrue(result["accident_id"].is_unique)
        summary, counts = summarize_heatmap(accidents.iloc[:0])
        self.assertEqual(counts["total_cases"], 0)
        self.assertEqual(len(summary), 168)
        self.assertEqual(int(summary["cases"].sum()), 0)

    def test_missing_coverage_is_distinct_from_zero_accidents(self):
        self.assertIsNone(coverage_gaps({}, [2025], ["A2"]))
        coverage = [{"year": 2025, "month": month,
                     "a1_annual_file_present": True, "a2_month_file_present": month != 2}
                    for month in range(1, 13)]
        metadata = {"coverage": coverage}
        self.assertEqual(coverage_gaps(metadata, [2025], ["A1"]), [])
        self.assertEqual(coverage_gaps(metadata, [2025], ["A1", "A2"]), ["2025-02"])
        self.assertEqual(len(coverage_gaps(metadata, [2024], ["A2"])), 12)

    def test_chart_schema_and_real_sample_totals(self):
        accidents = pd.read_parquet(ROOT / "data/samples/accidents.parquet")
        summary, counts = summarize_heatmap(accidents)
        expected = int((accidents["date_valid"] & accidents["time_valid"]).sum())
        self.assertEqual(counts["valid_time_cases"], expected)
        self.assertEqual(int(summary["cases"].sum()), expected)
        spec = build_heatmap_chart(summary).to_dict()
        self.assertEqual(spec["mark"]["type"], "rect")
        self.assertEqual(spec["encoding"]["x"]["sort"], list(range(24)))
        self.assertEqual(spec["encoding"]["y"]["sort"], WEEKDAYS)
        self.assertEqual(spec["encoding"]["color"]["field"], "cases")
        self.assertEqual(spec["encoding"]["x"]["field"], "hour")
        self.assertEqual(spec["encoding"]["y"]["field"], "weekday_label")
        self.assertEqual(spec["encoding"]["color"]["title"], "事故件數（件）")
        self.assertEqual([item["field"] for item in spec["encoding"]["tooltip"]],
                         ["weekday_label", "hour_label", "cases"])


class TimePageTests(unittest.TestCase):
    def setUp(self):
        self.accidents, self.participants = fixtures()
        loader = patch("utils.data_loader.load_data", return_value=(self.accidents, self.participants, True))
        loader.start()
        self.addCleanup(loader.stop)

    def open_page(self):
        app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=15).run()
        app.switch_page("pages/2_time.py").run()
        self.assertEqual(list(app.exception), [])
        return app

    def test_heatmap_table_and_valid_accident_metric_agree(self):
        app = self.open_page()
        self.assertEqual(len(app.get("arrow_vega_lite_chart")), 1)
        table = app.dataframe[0].value
        self.assertEqual(table.shape, (7, 24))
        self.assertEqual(table.index.tolist(), WEEKDAYS)
        self.assertEqual(table.columns.tolist(), list(range(24)))
        self.assertEqual(int(table.loc["週一", 0]), 2)
        self.assertEqual(int(table.loc["週日", 23]), 1)
        self.assertEqual(int(table.loc["週二", 0]), 0)
        total = int(table.to_numpy().sum())
        self.assertEqual(total, 3)
        self.assertEqual(app.metric[1].value, f"{total} 件")

    def test_no_chart_is_drawn_without_valid_accidents(self):
        self.accidents["time_valid"] = False
        app = self.open_page()
        self.assertEqual([m.value for m in app.metric], ["5 件", "0 件", "5 件"])
        self.assertEqual(len(app.get("arrow_vega_lite_chart")), 0)
        self.assertEqual(len(app.dataframe), 0)
        self.assertTrue(any("沒有日期與時間皆有效" in item.value for item in app.info))

    def test_global_and_vehicle_filters_and_empty_selection(self):
        app = self.open_page()
        self.assertEqual([m.value for m in app.metric], ["5 件", "3 件", "2 件"])
        app.multiselect(key="time_vehicles").set_value(["機車"]).run()
        self.assertEqual([m.value for m in app.metric], ["4 件", "2 件", "2 件"])
        app.multiselect(key="sb_years").set_value([2025]).run()
        self.assertEqual([m.value for m in app.metric], ["3 件", "1 件", "2 件"])
        app.multiselect(key="sb_cities").set_value(["臺南市"]).run()
        self.assertEqual([m.value for m in app.metric], ["1 件", "1 件", "0 件"])
        app.multiselect(key="sb_types").set_value(["A2"]).run()
        self.assertEqual([m.value for m in app.metric], ["0 件", "0 件", "0 件"])
        app.button[0].click().run()
        app.multiselect(key="time_vehicles").set_value([]).run()
        self.assertEqual([m.value for m in app.metric], ["0 件", "0 件", "0 件"])
        self.assertTrue(any("沒有符合的事故" in item.value for item in app.info))
        self.assertEqual(list(app.exception), [])

    def test_vehicle_state_survives_roundtrip_empty_results_and_reset(self):
        app = self.open_page()
        app.multiselect(key="time_vehicles").set_value(["機車"]).run()
        app.multiselect(key="sb_years").set_value([]).run()
        app.switch_page("pages/1_overview.py").run()
        app.switch_page("pages/2_time.py").run()
        self.assertEqual(app.multiselect(key="time_vehicles").value, ["機車"])
        app.button[0].click().run()
        self.assertEqual(app.multiselect(key="time_vehicles").value, ["機車"])
        self.assertEqual(app.metric[1].value, "2 件")
        app.multiselect(key="time_vehicles").set_value([]).run()
        app.switch_page("pages/1_overview.py").run()
        app.switch_page("pages/2_time.py").run()
        self.assertEqual(app.multiselect(key="time_vehicles").value, [])
        self.assertEqual(list(app.exception), [])

    def test_invalid_or_missing_time_data_shows_message(self):
        self.accidents["date_valid"] = False
        app = self.open_page()
        self.assertEqual(app.metric[1].value, "0 件")
        self.assertTrue(any("沒有日期與時間皆有效" in item.value for item in app.info))
        self.accidents.drop(columns=["weekday", "hour"], inplace=True)
        app.run()
        self.assertTrue(any("資料缺少" in item.value for item in app.info))
        self.assertEqual(list(app.exception), [])


if __name__ == "__main__":
    unittest.main()
