import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from components import monthly_trend as m  # noqa: E402


def _coverage(year, months, days=30):
    return [
        {"year": year, "month": month, "calendar_days": days, "covered_calendar_days": days if month in months else 0,
         "source_month_present": month in months}
        for month in range(1, 13)
    ]


class MonthlyTrendTests(unittest.TestCase):
    def setUp(self):
        self.accidents = pd.DataFrame({
            "accident_id": ["a", "b", "c", "d", "e"],
            "year": [2024, 2024, 2024, 2025, 2025],
            "city": ["臺北市"] * 5,
            "accident_type": ["A1", "A2", "A2", "A2", "A2"],
            "deaths": [2, 0, 0, 0, 0],
            "injuries": [1, 3, 1, 1, 1],
            "month": pd.array([1, 1, 3, 2, pd.NA], dtype="Int8"),
            "date_valid": [True, True, True, True, False],
        })
        self.metadata = {"coverage": _coverage(2024, range(1, 13)) + _coverage(2025, [1, 2, 3])}

    def test_cards_count_accidents_once(self):
        self.assertEqual(m.summarize_cards(self.accidents), {"accidents": 5, "a1": 1, "deaths": 2, "injuries": 7})

    def test_covered_months_zero_filled_and_missing_months_left_empty(self):
        years = [2024, 2025]
        monthly = m.summarize_monthly(self.accidents, m.coverage_table(self.metadata, years), years)
        row = lambda y, mo: monthly.loc[(monthly["year"] == y) & (monthly["month"] == mo)].iloc[0]
        self.assertEqual(row(2024, 1)["count"], 2)
        self.assertEqual(row(2024, 2)["count"], 0)          # covered, no accidents → 0
        self.assertTrue(pd.isna(row(2025, 4)["count"]))      # no source data → missing, not 0
        self.assertAlmostEqual(row(2024, 1)["daily_avg"], 2 / 30)
        # 月別加總＝日期有效且在涵蓋月份內的事故數
        self.assertEqual(int(monthly["count"].fillna(0).sum()), 4)
        self.assertEqual(m.coverage_notes(monthly, True), ["2025 年：僅涵蓋 1–3 月"])

    def test_line_chart_data_is_wide_and_keeps_missing_months_empty(self):
        years = [2024, 2025]
        monthly = m.summarize_monthly(self.accidents, m.coverage_table(self.metadata, years), years)
        df, year_columns, y_label = m.chart_data(monthly, m.MODE_DAILY)
        self.assertEqual(y_label, "每涵蓋日平均事故件數（件／日）")
        self.assertEqual(year_columns, ["2024年（件／日）", "2025年（件／日）"])   # 一個年度一條線，欄名帶單位
        self.assertEqual(df.columns.tolist(), ["月份", "2024年（件／日）", "2025年（件／日）"])
        self.assertEqual(df["月份"].tolist()[:3], ["01月", "02月", "03月"])
        self.assertEqual(df.loc[df["月份"] == "01月", "2025年（件／日）"].iloc[0], 0)   # covered, zero accidents
        self.assertTrue(pd.isna(df.loc[df["月份"] == "04月", "2025年（件／日）"].iloc[0]))  # not covered → gap
        self.assertEqual(m.year_colors(year_columns), [m.YEAR_COLORS[2024], m.YEAR_COLORS[2025]])
        _, total_columns, _ = m.chart_data(monthly, m.MODE_TOTAL)
        self.assertEqual(total_columns, ["2024年（件）", "2025年（件）"])   # 切換模式時單位跟著換

    def test_without_coverage_does_not_invent_zero_months(self):
        monthly = m.summarize_monthly(self.accidents, m.coverage_table({}, [2024]), [2024])
        self.assertTrue(pd.isna(monthly.loc[monthly["month"] == 2, "count"].iloc[0]))
        self.assertTrue(monthly["daily_avg"].isna().all())


class OverviewPageTests(unittest.TestCase):
    def setUp(self):
        accidents = pd.DataFrame({
            "accident_id": ["A1", "A2", "A3"],
            "year": [2024, 2025, 2025],
            "city": ["臺北市", "臺北市", "臺南市"],
            "accident_type": ["A2", "A2", "A1"],
            "deaths": [0, 0, 1],
            "injuries": [1, 1, 0],
            "month": pd.array([1, 2, 2], dtype="Int8"),
            "date_valid": [True, True, True],
        })
        accidents.attrs["metadata"] = {"coverage": _coverage(2024, range(1, 13)) + _coverage(2025, range(1, 13))}
        participants = pd.DataFrame({"accident_id": ["A1", "A2", "A3"], "vehicle_type": ["機車"] * 3, "age": [20, 30, 40]})
        loader = patch("utils.data_loader.load_data", return_value=(accidents, participants, True))
        loader.start()
        self.addCleanup(loader.stop)

    def test_overview_renders_cards_and_mode_survives_roundtrip(self):
        app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=15).run()
        app.switch_page("pages/1_overview.py").run()
        self.assertEqual(list(app.exception), [])
        metrics = {metric.label: metric.value for metric in app.metric}
        self.assertEqual(metrics["事故總件數"], "3 件")
        self.assertEqual(metrics["A1 事故件數"], "1 件")
        app.radio(key="overview_monthly_mode").set_value(m.MODE_DAILY).run()
        app.switch_page("pages/4_participants.py").run()
        app.switch_page("pages/1_overview.py").run()
        self.assertEqual(list(app.exception), [])
        self.assertEqual(app.radio(key="overview_monthly_mode").value, m.MODE_DAILY)

    def test_empty_selection_shows_warning(self):
        app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=15).run()
        app.switch_page("pages/1_overview.py").run()
        app.multiselect(key="sb_types").set_value([]).run()
        self.assertEqual(list(app.exception), [])
        self.assertEqual(app.metric[0].value, "0 件")


if __name__ == "__main__":
    unittest.main()
