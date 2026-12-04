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
from utils.data_columns import COLUMN_PROFILES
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
        data_loader._validated_source.clear()
        self.addCleanup(data_loader._validated_source.clear)

    def test_page_profiles_select_parquet_columns_and_preserve_values_and_row_counts(self):
        with patch.object(data_loader.st, "session_state", {}):
            full = data_loader.load_data()
            with patch.object(data_loader.pd, "read_parquet", wraps=pd.read_parquet) as reader:
                for profile, columns in COLUMN_PROFILES.items():
                    if profile == "full":
                        continue
                    data_loader.st.session_state.pop("_loaded_data", None)
                    data_loader.st.session_state.pop("_loaded_columns", None)
                    reader.reset_mock()
                    projected = data_loader.load_data(profile=profile)
                    for index, requested in enumerate(columns):
                        expected = full[index][[name for name in requested if name in full[index]]]
                        pd.testing.assert_frame_equal(projected[index], expected)
                        self.assertEqual(len(projected[index]), len(full[index]))
                    # Non-full profiles must project on disk, not read then trim.
                    for call in reader.call_args_list:
                        self.assertIsNotNone(call.kwargs.get("columns"))
                    if not columns[1]:
                        self.assertFalse(any(Path(call.args[0]).name == "participants.parquet" for call in reader.call_args_list))
            # A previous page's narrower snapshot cannot replace the full API.
            self.assertEqual(list(data_loader.load_data()[1]), list(full[1]))
            self.assertNotIn("age", data_loader.load_data(profile="time")[1])

    def test_next_page_only_reads_columns_missing_from_the_session(self):
        with patch.object(data_loader.st, "session_state", {}):
            home = data_loader.load_data(profile="home")
            with patch.object(data_loader.pd, "read_parquet", wraps=pd.read_parquet) as reader:
                overview = data_loader.load_data(profile="overview")
                self.assertTrue(reader.called)
                for call in reader.call_args_list:
                    self.assertEqual(Path(call.args[0]).name, "accidents.parquet")
                    self.assertTrue(set(call.kwargs["columns"]).isdisjoint(home[0].columns))
                reader.reset_mock()
                data_loader.load_data(profile="time")
                for call in reader.call_args_list:
                    if Path(call.args[0]).name == "accidents.parquet":
                        self.assertTrue(set(call.kwargs["columns"]).isdisjoint(overview[0].columns))

    def test_profile_snapshots_refresh_together_after_source_changes(self):
        with patch.object(data_loader.st, "session_state", {}):
            overview = data_loader.load_data(profile="overview")
            before = data_loader.load_data(profile="participants")
            path = self.directory / "participants.parquet"
            _, updated = tables()
            updated.loc[0, "age"] = 70
            updated.to_parquet(path, index=False)
            after = data_loader.load_data(profile="participants")
            self.assertEqual(before[1].loc[0, "age"], 25)
            self.assertEqual(after[1].loc[0, "age"], 70)
            self.assertIsNot(overview[0], data_loader.load_data(profile="overview")[0])

    def test_projection_keeps_validation_for_duplicates_orphans_and_missing_required_fields(self):
        for defect, profile, message in (
            ("duplicate", "home", "ID 不唯一"),
            ("orphan", "methods", "無法對應"),
            ("missing_age", "time", "缺少網站必要欄位"),
        ):
            with self.subTest(defect=defect):
                accidents, participants = tables()
                if defect == "duplicate":
                    accidents.loc[1, "accident_id"] = "a"
                elif defect == "orphan":
                    participants.loc[0, "accident_id"] = "outside"
                else:
                    participants = participants.drop(columns="age")
                accidents.to_parquet(self.directory / "accidents.parquet", index=False)
                participants.to_parquet(self.directory / "participants.parquet", index=False)
                data_loader._validated_source.clear()
                with patch.object(data_loader.st, "session_state", {}):
                    with self.assertRaisesRegex(ValueError, message):
                        data_loader.load_data(profile=profile)

    def test_mock_then_real_sample_preserve_profile_and_source_switching(self):
        with patch.object(data_loader, "DATA_DIR", self.root / "missing"), patch.object(data_loader.st, "session_state", {}):
            mock = data_loader.load_data(profile="time")
            self.assertTrue(mock[2])
            self.assertEqual(mock[0].attrs["metadata"]["source_mode"], "mock")
            self.assertEqual(list(mock[1]), ["accident_id", "vehicle_type"])
            sample_dir = self.root / "data" / "samples"
            sample_dir.mkdir()
            for name in ("accidents.parquet", "participants.parquet"):
                (sample_dir / name).write_bytes((self.directory / name).read_bytes())
            sample = data_loader.load_data(profile="time")
            self.assertTrue(sample[2])
            self.assertEqual(sample[0].attrs["metadata"]["source_mode"], "sample")
            self.assertEqual(len(sample[0]), 3)
            # Optional newer fields stay absent, preserving UI fallbacks.
            self.assertNotIn("datetime_valid", sample[0])
            self.assertNotIn("age", sample[1])

    def test_all_pages_run_with_actual_projected_files_and_keep_separate_snapshots(self):
        app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()
        self.assertFalse(app.exception)
        for page in ("pages/1_overview.py", "pages/2_time.py", "pages/3_map.py", "pages/4_participants.py", "pages/5_methods.py"):
            app.switch_page(page).run()
            self.assertFalse(app.exception)
        snapshots = app.session_state["_loaded_data"][1]
        self.assertEqual(set(snapshots), set(COLUMN_PROFILES) - {"full"})
        self.assertEqual(len(snapshots["methods"][1]), 4)
        self.assertEqual(len(snapshots["methods"][1].columns), 0)
        self.assertNotIn("age", snapshots["time"][1])
        app.switch_page("pages/2_time.py").run()
        self.assertFalse(app.exception)
        self.assertEqual(app.metric[1].value, "3 件")
        app.multiselect(key="sb_years").set_value([2025]).run()
        self.assertEqual(app.metric[1].value, "2 件")
        app.switch_page("pages/4_participants.py").run()
        self.assertFalse(app.exception)
        self.assertEqual(app.metric[0].value, "2 人次")
        app.button[0].click().run()
        self.assertEqual(app.metric[0].value, "4 人次")

    def test_unknown_profile_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "未知的資料欄位設定"):
            data_loader.load_data(profile="typo")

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
            with patch.object(data_loader.pc, "count_distinct", wraps=data_loader.pc.count_distinct) as validator:
                refreshed = data_loader.load_data()
                self.assertEqual(refreshed[0].attrs["metadata"]["note"], "new metadata")
                # Updating metadata.json alone should not re-validate unchanged Parquet IDs.
                self.assertFalse(validator.called)
            (self.directory / "participants.parquet").unlink()
            with self.assertRaisesRegex(ValueError, "必須一起提供"):
                data_loader.load_data()

    def test_zero_column_profile_loads_metadata_without_reading_payload(self):
        with patch.dict(data_loader.COLUMN_PROFILES, {"counts_only": ((), ())}):
            with patch.object(data_loader.st, "session_state", {}):
                with patch.object(data_loader.pd, "read_parquet", wraps=pd.read_parquet) as reader:
                    acc, part, is_sample = data_loader.load_data(profile="counts_only")
                    self.assertFalse(is_sample)
                    self.assertFalse(reader.called)
                    self.assertEqual((len(acc), len(part)), (3, 4))
                    self.assertEqual(acc.attrs["metadata"]["years"], [2024, 2025])

    def test_shared_filter_masks_stay_consistent_across_profiles_and_selections(self):
        state = {}
        with patch.object(data_loader.st, "session_state", state):
            time_acc, time_part, _ = data_loader.load_data(profile="time")
            part_acc, part_part, _ = data_loader.load_data(profile="participants")
            t_acc, t_part = filter_data(time_acc, time_part, [2025], ["臺北市", "臺南市"], ["A1", "A2"])
            p_acc, p_part = filter_data(part_acc, part_part, [2025], ["臺北市", "臺南市"], ["A1", "A2"])
            self.assertEqual(t_acc["accident_id"].tolist(), ["b", "c"])
            self.assertEqual(p_acc["accident_id"].tolist(), ["b", "c"])
            self.assertEqual(t_part["accident_id"].tolist(), ["b", "c"])
            self.assertEqual(p_part["accident_id"].tolist(), ["b", "c"])
            # Full selection reuses validated snapshots without dropping rows.
            full_acc, full_part = filter_data(part_acc, part_part, [2024, 2025], ["臺北市", "臺南市"], ["A1", "A2"])
            self.assertIs(full_acc, part_acc)
            self.assertIs(full_part, part_part)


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
