"""Correctness at the boundaries introduced by session-local data reuse."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from utils import data_loader
from utils.data_cache import session_result
from utils.filters import filter_data, filter_vehicle_data


def tables():
    accidents = pd.DataFrame({
        "accident_id": ["a", "b", "c"], "year": [2024, 2025, 2025],
        "city": ["臺北市", "臺北市", "臺南市"], "accident_type": ["A2", "A2", "A1"],
        "deaths": [0, 0, 1], "injuries": [1, 2, 0],
        "datetime": pd.to_datetime(["2024-01-01 00:00", "2025-01-01 17:00", "2025-01-04 23:00"]),
        "hour": [0, 17, 23], "weekday": [0, 2, 5], "month": [1, 1, 1],
        "date_valid": [True] * 3, "time_valid": [True] * 3,
        "latitude": [25.03, 25.031, None], "longitude": [121.564, 121.565, None],
        "coordinate_valid": [True, True, False],
        "location": ["忠孝東路", "忠孝東路", "缺座標地點"],
        "main_cause": ["駕駛人", "駕駛者", "其他"],
        "hotspot_key": ["road", "road", "unlocated"],
        "hotspot_label": ["忠孝東路", "忠孝東路", "缺座標地點"],
        "hotspot_kind": ["road_segment"] * 3,
    })
    accidents["date"] = accidents["datetime"].dt.normalize()
    participants = pd.DataFrame({
        "accident_id": ["a", "a", "b", "c"],
        "vehicle_type": ["機車", "小客車", "小客車", "機車"], "age": [25, 40, 35, 60],
    })
    return accidents, participants


class LoaderSessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.directory = self.root / "data" / "processed"
        self.directory.mkdir(parents=True)
        accidents, participants = tables()
        accidents.to_parquet(self.directory / "accidents.parquet", index=False)
        participants.to_parquet(self.directory / "participants.parquet", index=False)
        self.metadata = self.directory / "metadata.json"
        self.metadata.write_text(json.dumps({"years": [2024, 2025]}), encoding="utf-8")
        for name, value in (("DATA_DIR", self.directory), ("ROOT", self.root)):
            patcher = patch.object(data_loader, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        data_loader._load_cached.clear()
        self.addCleanup(data_loader._load_cached.clear)

    def test_sessions_do_not_share_mutable_tables(self):
        with patch.object(data_loader.st, "session_state", {}):
            first = data_loader.load_data()
            first[1].loc[0, "age"] = 99
        with patch.object(data_loader.st, "session_state", {}):
            second = data_loader.load_data()
            self.assertEqual(second[1].loc[0, "age"], 25)

    def test_changed_file_refreshes_data_and_invalidates_derived_views(self):
        state = {}
        with patch.object(data_loader.st, "session_state", state):
            before = data_loader.load_data()
            state["_data_view_old"] = "stale"
            path = self.directory / "participants.parquet"
            old_time = path.stat().st_mtime_ns
            updated = before[1].copy()
            updated.loc[0, "age"] = 70
            updated.to_parquet(path, index=False)
            os.utime(path, ns=(old_time + 1_000_000, old_time + 1_000_000))
            after = data_loader.load_data()
            self.assertEqual(after[1].loc[0, "age"], 70)
            self.assertEqual(before[1].loc[0, "age"], 25)
            self.assertNotIn("_data_view_old", state)

    def test_metadata_updates_and_incomplete_data_are_not_hidden_by_session_cache(self):
        with patch.object(data_loader.st, "session_state", {}):
            data_loader.load_data()
            self.metadata.write_text(json.dumps({"years": [2024, 2025], "note": "new metadata"}), encoding="utf-8")
            refreshed = data_loader.load_data()
            self.assertEqual(refreshed[0].attrs["metadata"]["note"], "new metadata")
            (self.directory / "participants.parquet").unlink()
            with self.assertRaisesRegex(ValueError, "必須一起提供"):
                data_loader.load_data()


class DataViewTests(unittest.TestCase):
    def setUp(self):
        self.accidents, self.participants = tables()
        for frame in (self.accidents, self.participants):
            frame.attrs["_source_version"] = ("test",)
        self.state = {}
        patcher = patch.object(data_loader.st, "session_state", self.state)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_changing_global_and_vehicle_selections_cannot_reuse_stale_results(self):
        for years, cities, kinds, vehicles in (
            ([2024, 2025], ["臺北市", "臺南市"], ["A1", "A2"], ["機車", "小客車"]),
            ([2025], ["臺北市"], ["A2"], ["機車"]),
            ([2025], ["臺南市"], ["A1"], ["機車"]),
            ([], ["臺北市"], ["A2"], ["小客車"]),
            ([2024, 2025], ["臺北市", "臺南市"], ["A1", "A2"], []),
        ):
            with self.subTest(years=years, cities=cities, vehicles=vehicles):
                acc, part = filter_data(self.accidents, self.participants, years, cities, kinds)
                actual, selected_part = filter_vehicle_data(acc, part, vehicles, key_prefix="test")
                expected = self.accidents.loc[
                    self.accidents["year"].isin(years) & self.accidents["city"].isin(cities)
                    & self.accidents["accident_type"].isin(kinds)
                ]
                ids = self.participants.loc[self.participants["vehicle_type"].isin(vehicles), "accident_id"]
                self.assertEqual(actual["accident_id"].tolist(), expected.loc[expected["accident_id"].isin(ids), "accident_id"].tolist())
                self.assertTrue(selected_part["accident_id"].isin(expected["accident_id"]).all())

    def test_full_selection_still_excludes_orphan_participant_rows(self):
        self.participants.loc[len(self.participants)] = ["outside", "機車", 50]
        acc, part = filter_data(self.accidents, self.participants, [2024, 2025], ["臺北市", "臺南市"], ["A1", "A2"])
        self.assertEqual(acc["accident_id"].tolist(), ["a", "b", "c"])
        self.assertEqual(part["accident_id"].tolist(), ["a", "a", "b", "c"])

    def test_optional_participant_work_does_not_change_the_accident_scope(self):
        args = (self.accidents, self.participants, [2025], ["臺北市"], ["A2"])
        acc_only, skipped = filter_data(*args, include_participants=False)
        acc, part = filter_data(*args)
        pd.testing.assert_frame_equal(acc_only, acc)
        self.assertTrue(skipped.empty)
        self.assertEqual(part["accident_id"].tolist(), ["b"])

    def test_unversioned_editable_data_is_not_cached(self):
        self.accidents.attrs.clear()
        first = session_result("editable", (self.accidents,), (), lambda: self.accidents["injuries"].sum())
        self.accidents.loc[0, "injuries"] = 20
        second = session_result("editable", (self.accidents,), (), lambda: self.accidents["injuries"].sum())
        self.assertEqual(first, 3)
        self.assertEqual(second, 22)

    def test_new_frame_with_same_version_invalidates_previous_result(self):
        first = session_result("replacement", (self.accidents,), (), lambda: len(self.accidents))
        subset = self.accidents.iloc[:1].copy()
        second = session_result("replacement", (subset,), (), lambda: len(subset))
        self.assertEqual((first, second), (3, 1))


class ReadOnlyPageTests(unittest.TestCase):
    def test_cached_pages_track_age_vehicle_day_and_global_filter_changes(self):
        accidents, participants = tables()
        participants["age"] = [0, 40, 100, 60]
        for frame in (accidents, participants):
            frame.attrs["_source_version"] = ("test",)
        with patch("utils.data_loader.load_data", return_value=(accidents, participants, True)):
            app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()
            app.switch_page("pages/4_participants.py").run()
            self.assertEqual(app.metric[0].value, "4 人次")
            app.checkbox(key="participants_age_exclude_review").check().run()
            self.assertEqual(app.metric[0].value, "2 人次")
            app.radio(key="participants_age_bin_width").set_value(10).run()
            self.assertEqual(app.metric[0].value, "2 人次")
            app.checkbox(key="participants_age_exclude_review").uncheck().run()
            self.assertEqual(app.metric[0].value, "4 人次")
            app.multiselect(key="participants_vehicles").set_value(["機車"]).run()
            self.assertEqual(app.metric[0].value, "2 人次")
            app.checkbox(key="participants_age_exclude_review").check().run()
            self.assertEqual(app.metric[0].value, "1 人次")
            app.multiselect(key="participants_vehicles").set_value([]).run()
            self.assertEqual(app.metric[0].value, "0 人次")
            app.switch_page("pages/2_time.py").run()
            self.assertEqual(app.metric[1].value, "3 件")
            app.radio(key="time_day_group").set_value("週末").run()
            self.assertEqual(app.metric[1].value, "1 件")
            app.radio(key="time_day_group").set_value("平日").run()
            self.assertEqual(app.metric[1].value, "2 件")
            app.multiselect(key="time_vehicles").set_value(["小客車"]).run()
            app.multiselect(key="sb_years").set_value([2025]).run()
            self.assertEqual(app.metric[1].value, "1 件")
            app.multiselect(key="sb_years").set_value([]).run()
            self.assertEqual(app.metric[1].value, "0 件")
            app.button[0].click().run()
            self.assertEqual(app.metric[1].value, "2 件")
            self.assertFalse(app.exception)
            app.switch_page("pages/4_participants.py").run()
            self.assertEqual(app.metric[0].value, "0 人次")
            self.assertFalse(app.exception)

    def test_pages_and_local_controls_do_not_mutate_session_source_frames(self):
        accidents, participants = tables()
        for frame in (accidents, participants):
            frame.attrs["_source_version"] = ("test",)
        before_acc, before_part = accidents.copy(deep=True), participants.copy(deep=True)
        with patch("utils.data_loader.load_data", return_value=(accidents, participants, True)):
            app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()
            for page in ("pages/1_overview.py", "pages/2_time.py", "pages/3_map.py", "pages/4_participants.py"):
                app.switch_page(page).run()
                self.assertFalse(app.exception)
                if page == "pages/3_map.py":
                    app.slider(key="spatial_hours").set_value((17, 23)).run()
                    self.assertFalse(app.exception)
                if page == "pages/4_participants.py":
                    app.checkbox(key="participants_age_exclude_review").check().run()
                    self.assertFalse(app.exception)
            app.switch_page("pages/2_time.py").run()
            app.radio(key="time_day_group").set_value("週末").run()
            self.assertFalse(app.exception)
        pd.testing.assert_frame_equal(accidents, before_acc)
        pd.testing.assert_frame_equal(participants, before_part)


if __name__ == "__main__":
    unittest.main()
