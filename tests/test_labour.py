from contextlib import redirect_stdout
from datetime import datetime, timezone
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from src.observations import ONS_DEFINITIONS
from unittest.mock import patch

import pandas as pd

from src.config import CPI_INDEX, UNEMPLOYMENT, WAGES
from src import labour
from src.labour import MATCHED_CPI_GROWTH, REAL_GROWTH, add_changes, add_labour_windows, add_wage_adjustment, prepare_series


class LabourTests(unittest.TestCase):
    def setUp(self):
        self.retrieved = datetime(2026, 12, 20, tzinfo=timezone.utc)
        self.price_column = CPI_INDEX["value_column"]
        self.pay_column = WAGES["value_column"]

    def test_middle_month_unemployment_and_final_month_wages_align(self):
        unemployment = pd.DataFrame({"date": [pd.Timestamp("2025-12-01")], "rate": [4.0]})
        wages = pd.DataFrame({"date": [pd.Timestamp("2026-01-01")], "pay": [3.0]})
        unemployment = add_labour_windows(unemployment, UNEMPLOYMENT["end_month_offset"])
        wages = add_labour_windows(wages, WAGES["end_month_offset"])
        self.assertEqual(unemployment.iloc[0]["ons_reference_month"], pd.Timestamp("2025-12-01"))
        self.assertEqual(unemployment.iloc[0]["window_start"], pd.Timestamp("2025-11-01"))
        self.assertEqual(unemployment.iloc[0]["window_end"], pd.Timestamp("2026-01-31"))
        self.assertEqual(wages.iloc[0]["window_start"], unemployment.iloc[0]["window_start"])
        self.assertEqual(wages.iloc[0]["window_end"], unemployment.iloc[0]["window_end"])

    def test_changes_use_three_and_twelve_month_lags_in_percentage_points(self):
        rates = pd.DataFrame({"rate_pct": [4] * 12 + [7, 8, 9]})
        result = add_changes(rates, ["rate_pct"])
        self.assertTrue(result["rate_change_vs_preceding_window_pp"].iloc[:3].isna().all())
        self.assertTrue(result["rate_change_vs_year_earlier_pp"].iloc[:12].isna().all())
        self.assertEqual(result["rate_change_vs_preceding_window_pp"].iloc[-1], 5)
        self.assertEqual(result["rate_change_vs_year_earlier_pp"].iloc[-1], 5)

    def test_cpi_matches_both_complete_windows_and_uses_a_ratio(self):
        dates = pd.date_range("2024-01-01", periods=16, freq="MS")
        prices = pd.DataFrame({"date": dates, self.price_column: [90, 100, 110] + [100] * 9 + [99, 110, 121, 300]})
        wages = pd.DataFrame({"window_end": [pd.Timestamp("2025-03-31")], self.pay_column: [21.0]})
        result = add_wage_adjustment(wages, prices).iloc[0]
        self.assertEqual(result["cpi_index_window_average"], 110)
        self.assertEqual(result["cpi_index_year_earlier_window_average"], 100)
        self.assertAlmostEqual(result[MATCHED_CPI_GROWTH], 10)
        self.assertAlmostEqual(result[REAL_GROWTH], 10)

    def test_missing_cpi_leaves_real_growth_blank_and_retains_nominal_pay(self):
        dates = pd.date_range("2024-01-01", periods=15, freq="MS")
        prices = pd.DataFrame({"date": dates, self.price_column: [100.0] * 15}).drop(index=13)
        wages = pd.DataFrame({"window_end": pd.to_datetime(["2025-03-31", "2025-04-30"]), self.pay_column: [5, 6]})
        result = add_wage_adjustment(wages, prices)
        self.assertEqual(list(result[self.pay_column]), [5, 6])
        self.assertTrue(result[REAL_GROWTH].isna().all())

    def test_nonpositive_price_index_is_rejected(self):
        prices = pd.DataFrame({"date": [pd.Timestamp("2024-01-01")], self.price_column: [0.0]})
        with self.assertRaisesRegex(ValueError, "CPI index values must be positive"):
            add_wage_adjustment(pd.DataFrame(), prices)

    def unemployment_payload(self):
        return {
            "description": {"cdid": "MGSX", "datasetId": "LMS", "date": "1971 APR", "title": "Unemployment rate (aged 16 and over, seasonally adjusted): %", "unit": "%"},
            "months": [{"date": f"1971 {month}", "value": "4.0"} for month in ("FEB", "MAR", "APR")],
        }

    def test_freshness_validates_the_original_ons_reference_month(self):
        df, report = prepare_series(self.unemployment_payload(), UNEMPLOYMENT, self.retrieved)
        self.assertEqual(len(df), 3)
        self.assertEqual(report["latest_observation_period"], "1971-04")
        self.assertEqual(report["advertised_latest_period"], "1971-04")

    def test_source_guard_rejects_wrong_series(self):
        with self.assertRaisesRegex(ValueError, "Expected ONS series KAI9"):
            prepare_series(self.unemployment_payload(), WAGES, self.retrieved)

    def test_missing_duplicate_and_unreadable_windows_are_rejected(self):
        for edit, pattern in (
            (lambda rows: rows.pop(1), "Missing months: 1971-03"),
            (lambda rows: rows.append(rows[0]), "Duplicate months: 1971-02"),
            (lambda rows: rows[1].update(value=""), "Invalid date or UK unemployment rate"),
        ):
            with self.subTest(pattern=pattern):
                payload = self.unemployment_payload()
                edit(payload["months"])
                with self.assertRaisesRegex(ValueError, pattern):
                    prepare_series(payload, UNEMPLOYMENT, self.retrieved)

    def test_missing_start_or_advertised_end_is_rejected(self):
        payload = self.unemployment_payload()
        payload["months"].pop(0)
        with self.assertRaisesRegex(ValueError, "missing its known history"):
            prepare_series(payload, UNEMPLOYMENT, self.retrieved)
        payload = self.unemployment_payload()
        payload["months"].pop()
        with self.assertRaisesRegex(ValueError, "latest reference month advertised"):
            prepare_series(payload, UNEMPLOYMENT, self.retrieved)

    def test_main_exports_both_series_and_reports_historical_statistics(self):
        def payload(indicator, start, count, value):
            months = pd.date_range(start, periods=count, freq="MS")
            return {
                "description": {"cdid": indicator["series_id"], "datasetId": indicator["dataset_id"],
                                "date": months[-1].strftime("%Y %b"),
                                "title": ONS_DEFINITIONS[indicator["series_id"]][0],
                                "unit": ONS_DEFINITIONS[indicator["series_id"]][1]},
                "months": [{"date": month.strftime("%Y %b"), "value": value} for month in months],
            }

        with TemporaryDirectory() as directory, redirect_stdout(StringIO()) as stdout:
            folder = Path(directory)
            output_keys = ["data_file", "analysis_file", "freshness_file", "chart_file"]
            unemployment_paths = {key: folder / f"unemployment_{key}" for key in output_keys}
            wages_paths = {key: folder / f"wages_{key}" for key in output_keys}
            responses = {
                UNEMPLOYMENT["source_url"]: self.unemployment_payload(),
                WAGES["source_url"]: payload(WAGES, "2001-03-01", 4, "3.0"),
                CPI_INDEX["source_url"]: payload(CPI_INDEX, "1988-01-01", 162, "100"),
            }
            with patch.dict(UNEMPLOYMENT, unemployment_paths), patch.dict(WAGES, wages_paths), patch.object(
                labour, "download_json", side_effect=responses.__getitem__
            ), patch.object(labour, "create_chart") as chart:
                self.assertEqual(labour.main(), 0)
            self.assertEqual(chart.call_count, 2)
            self.assertIn("Historical mean 4.00%", stdout.getvalue())
            self.assertIn("CPI-adjusted estimate: 3.0%", stdout.getvalue())
            self.assertEqual(len(pd.read_csv(unemployment_paths["analysis_file"])), 3)
            self.assertEqual(len(pd.read_csv(wages_paths["analysis_file"])), 4)
            metadata = json.loads(wages_paths["freshness_file"].read_text())
            self.assertEqual(metadata["latest_real_pay_window_end"], "2001-06-30")
            self.assertEqual(metadata["cpi_input"]["series_id"], "D7BT")
