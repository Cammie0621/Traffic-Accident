"""Prevent sample/filter state from being mistaken for the fixed report scope."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
FULL = ROOT / 'data/processed/accidents.parquet'


class MethodsPageTests(unittest.TestCase):
    def test_sample_warning_and_report_do_not_modify_existing_filters(self):
        accidents = pd.DataFrame({'accident_id': ['sample'], 'year': [2025]})
        participants = pd.DataFrame({'accident_id': ['sample']})
        with patch('utils.data_loader.load_data', return_value=(accidents, participants, True)):
            app = AppTest.from_file(str(ROOT / 'app.py'), default_timeout=20).run()
            selections = {'global_years': [2025], 'global_cities': ['臺北市'], 'global_types': []}
            for key, value in selections.items():
                app.session_state[key] = value
            app.switch_page('pages/5_methods.py').run()
            self.assertEqual(list(app.exception), [])
            self.assertTrue(any('不是由本機樣本推估' in item.value for item in app.warning))
            self.assertTrue(any('不隨其他頁面' in item.value for item in app.info))
            self.assertEqual(len(app.dataframe[0].value), 6)
            for key, value in selections.items():
                self.assertEqual(app.session_state[key], value)
            self.assertTrue(any('事故 1 件' in item.value for item in app.markdown))

    @unittest.skipUnless(FULL.is_file(), '需五年完整資料核對固定報告快照')
    def test_report_city_table_matches_independent_full_data_counts(self):
        app = AppTest.from_file(str(ROOT / 'app.py'), default_timeout=60).run()
        app.switch_page('pages/5_methods.py').run()
        self.assertEqual(list(app.exception), [])
        self.assertEqual(list(app.warning), [])
        accidents = pd.read_parquet(FULL, columns=['accident_id', 'city', 'year'])
        actual = accidents.groupby(['city', 'year'], observed=True).accident_id.nunique()
        report = app.dataframe[0].value.set_index('城市')
        for city in report.index:
            for year in range(2021, 2026):
                self.assertEqual(int(report.loc[city, str(year)]), int(actual.loc[city, year]))
        self.assertEqual(int(report['五年合計'].sum()), accidents.accident_id.nunique())


if __name__ == '__main__':
    unittest.main()
