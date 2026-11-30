"""五年 Release 資料的整合驗證；未下載完整資料時自動略過。"""
import json
import sys
import unittest
from pathlib import Path

import pandas as pd
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from components.time_patterns import DAY_GROUPS, coverage_gaps, select_vehicle_accidents, summarize_heatmap, summarize_time_patterns
from utils.data_loader import load_data

DATA_DIR = ROOT / "data/processed"
FULL_DATA_AVAILABLE = all((DATA_DIR / name).is_file() for name in (
    "accidents.parquet", "participants.parquet", "metadata.json",
))
# README 指定的 data-2021-2025-v1 Release，各年度事故總數。
EXPECTED_YEARS = {2021: 241022, 2022: 250905, 2023: 275067, 2024: 268662, 2025: 273821}


@unittest.skipUnless(FULL_DATA_AVAILABLE, "需先下載 README 的五年資料至 data/processed")
class FullDataTimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.accidents, cls.participants, cls.is_sample = load_data()

    def test_loader_uses_full_release_and_tables_reconcile(self):
        self.assertFalse(self.is_sample)
        self.assertEqual(self.accidents.attrs["metadata"]["source_mode"], "processed")
        self.assertEqual(len(self.accidents), 1309477)
        self.assertEqual(len(self.participants), 2953984)
        self.assertTrue(self.accidents["accident_id"].is_unique)
        self.assertTrue(self.participants["accident_id"].isin(self.accidents["accident_id"]).all())
        self.assertEqual(int(self.participants["age_valid"].sum()), 2799962)
        self.assertEqual(self.accidents.groupby("year").size().to_dict(), EXPECTED_YEARS)
        self.assertEqual(coverage_gaps(self.accidents.attrs["metadata"], list(EXPECTED_YEARS), ["A1", "A2"]), [])

    def test_full_heatmap_matches_independently_parsed_datetimes(self):
        summary, counts = summarize_heatmap(self.accidents)
        # 由原本日期時間重新取星期、小時，獨立核對圖表的 168 格。
        dates = pd.to_datetime(self.accidents["datetime"], errors="coerce")
        expected = pd.crosstab(dates.dt.dayofweek, dates.dt.hour).reindex(
            index=range(7), columns=range(24), fill_value=0
        )
        actual = summary.pivot(index="weekday", columns="hour", values="cases")
        self.assertEqual(actual.shape, (7, 24))
        self.assertTrue((actual.to_numpy() == expected.to_numpy()).all())
        self.assertEqual(counts["valid_time_cases"], int(dates.notna().sum()))
        self.assertEqual(int(summary["cases"].sum()), counts["valid_time_cases"])
        self.assertEqual(counts["total_cases"], counts["valid_time_cases"] + counts["excluded_time_cases"])
        print("Full-data heatmap: " + json.dumps(counts))

    def test_year_city_and_accident_type_subsets_reconcile(self):
        for column, values in [("year", list(EXPECTED_YEARS)),
                               ("city", self.accidents["city"].unique()),
                               ("accident_type", ["A1", "A2"])]:
            for value in values:
                with self.subTest(column=column, value=value):
                    cases = self.accidents.loc[self.accidents[column].eq(value)]
                    summary, counts = summarize_heatmap(cases)
                    expected = int((cases["date_valid"] & cases["time_valid"] & cases["datetime_valid"]).sum())
                    self.assertEqual(counts["total_cases"], len(cases))
                    self.assertEqual(counts["valid_time_cases"], expected)
                    self.assertEqual(int(summary["cases"].sum()), expected)

    def test_day_group_hourly_totals_match_independent_datetimes(self):
        dates = pd.to_datetime(self.accidents["datetime"], errors="coerce")
        totals = {}
        for group, days in DAY_GROUPS.items():
            with self.subTest(group=group):
                selected = dates.loc[dates.dt.dayofweek.isin(days)]
                expected = selected.dt.hour.value_counts().reindex(range(24), fill_value=0)
                heatmap, hourly, counts = summarize_time_patterns(self.accidents, group)
                self.assertEqual(hourly["cases"].tolist(), expected.tolist())
                self.assertEqual(int(heatmap["cases"].sum()), len(selected))
                self.assertEqual(counts["valid_time_cases"], len(selected))
                self.assertEqual(counts["total_cases"], counts["valid_time_cases"] + counts["other_day_cases"] + counts["excluded_time_cases"])
                totals[group] = len(selected)
        self.assertEqual(totals["全部"], totals["平日"] + totals["週末"])
        print("Full-data day groups: " + json.dumps(totals))

    def test_vehicle_union_does_not_double_count_full_cases(self):
        sets = {
            vehicle: set(self.participants.loc[self.participants["vehicle_type"].eq(vehicle), "accident_id"])
            for vehicle in ["機車", "小客車"]
        }
        self.assertGreater(len(sets["機車"] & sets["小客車"]), 0)
        for vehicles in [["機車"], ["小客車"], ["機車", "小客車"], []]:
            with self.subTest(vehicles=vehicles):
                expected_ids = set().union(*(sets[v] for v in vehicles))
                cases = select_vehicle_accidents(self.accidents, self.participants, vehicles)
                self.assertEqual(set(cases["accident_id"]), expected_ids)
                self.assertTrue(cases["accident_id"].is_unique)
                summary, counts = summarize_heatmap(cases)
                self.assertEqual(int(summary["cases"].sum()), counts["valid_time_cases"])

    def test_time_page_displays_full_data_and_matching_heatmap(self):
        app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()
        app.switch_page("pages/2_time.py").run()
        self.assertEqual(list(app.exception), [])
        self.assertFalse(any("開發小樣本" in caption.value for caption in app.caption))
        self.assertEqual(app.metric[0].value, "1,309,477 件")
        self.assertEqual(len(app.get("arrow_vega_lite_chart")), 2)
        table = app.dataframe[0].value
        valid_count = int((self.accidents["date_valid"] & self.accidents["time_valid"] & self.accidents["datetime_valid"]).sum())
        self.assertEqual(table.shape, (7, 24))
        self.assertEqual(int(table.to_numpy().sum()), valid_count)
        self.assertEqual(app.metric[1].value, f"{valid_count:,} 件")
        self.assertEqual(int(app.dataframe[1].value["事故件數（件）"].sum()), valid_count)

        # 用完整資料直接操作車種控制，核對單選、聯集、空選與跨頁還原。
        for vehicles in [["小客車"], ["機車", "小客車"], []]:
            with self.subTest(vehicles=vehicles):
                ids = self.participants.loc[self.participants["vehicle_type"].isin(vehicles), "accident_id"].unique()
                expected = self.accidents.loc[self.accidents["accident_id"].isin(ids)]
                expected_valid = int((expected["date_valid"] & expected["time_valid"] & expected["datetime_valid"]).sum())
                app.multiselect(key="time_vehicles").set_value(vehicles).run()
                self.assertEqual(list(app.exception), [])
                self.assertEqual(app.metric[0].value, f"{len(expected):,} 件")
                self.assertEqual(app.metric[1].value, f"{expected_valid:,} 件")
                if expected_valid:
                    self.assertEqual(int(app.dataframe[0].value.to_numpy().sum()), expected_valid)
                else:
                    self.assertEqual(len(app.get("arrow_vega_lite_chart")), 0)
                    self.assertTrue(any("尚未選擇車種" in item.value for item in app.info))
        app.switch_page("pages/1_overview.py").run()
        app.switch_page("pages/2_time.py").run()
        self.assertEqual(list(app.exception), [])
        self.assertEqual(app.multiselect(key="time_vehicles").value, [])
        self.assertEqual(app.metric[0].value, "0 件")
        app.button[0].click().run()
        self.assertEqual(app.multiselect(key="time_vehicles").value, [])


if __name__ == "__main__":
    unittest.main()
