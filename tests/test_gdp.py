from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd

from src import gdp


class GDPTests(unittest.TestCase):
    def setUp(self):
        # Synthetic data keep the arithmetic easy to check by hand.
        values = [100, 100, 100, 110, 110, 110, 120, 120, 120, 130, 130, 130, 150]
        months = pd.date_range("1997-01-01", periods=len(values), freq="MS")
        self.data = {
            "description": {"cdid": "ECY2", "datasetId": "MGDP", "date": "1998 JAN", "title": "Gross Value Added - Monthly (Index 1dp) :CVM SA", "unit": ""},
            "months": [
                {"year": str(month.year), "month": month.strftime("%B"), "value": str(value)}
                for month, value in zip(months, values)
            ],
            "quarters": [{"date": "1997 Q1", "value": "900"}],
        }

    def test_cleaner_preserves_all_monthly_rows_and_orders_them(self):
        self.data["months"].reverse()
        cleaned = gdp.clean_gdp_data(self.data)
        self.assertEqual(cleaned.columns.tolist(), ["date", "real_gdp_index"])
        self.assertEqual(len(cleaned), 13)
        self.assertEqual(cleaned.iloc[0]["date"], pd.Timestamp("1997-01-01"))
        self.assertEqual(cleaned.iloc[-1]["real_gdp_index"], 150)

    def test_monthly_and_annual_growth_use_different_comparison_months(self):
        result = gdp.calculate_gdp_growth(gdp.clean_gdp_data(self.data))
        self.assertAlmostEqual(result[gdp.MONTHLY_GROWTH].iloc[-1], (150 / 130 - 1) * 100)
        self.assertAlmostEqual(result[gdp.ANNUAL_GROWTH].iloc[-1], 50.0)
        self.assertTrue(result[gdp.MONTHLY_GROWTH].iloc[:1].isna().all())
        self.assertTrue(result[gdp.ANNUAL_GROWTH].iloc[:12].isna().all())

    def test_rolling_growth_compares_adjacent_three_month_windows(self):
        result = gdp.calculate_gdp_growth(gdp.clean_gdp_data(self.data))
        latest_average = (130 + 130 + 150) / 3
        previous_average = (120 + 120 + 130) / 3
        self.assertAlmostEqual(result[gdp.ROLLING_INDEX].iloc[-1], latest_average)
        self.assertAlmostEqual(result[gdp.ROLLING_GROWTH].iloc[-1], (latest_average / previous_average - 1) * 100)
        self.assertTrue(result[gdp.ROLLING_INDEX].iloc[:2].isna().all())
        self.assertTrue(result[gdp.ROLLING_GROWTH].iloc[:5].isna().all())
        self.assertAlmostEqual(result[gdp.ROLLING_GROWTH].iloc[5], 10.0)

    def test_missing_and_duplicate_months_are_rejected(self):
        self.data["months"][1] = self.data["months"][0].copy()
        with self.assertRaisesRegex(ValueError, "Duplicate months: 1997-01.*Missing months: 1997-02"):
            gdp.clean_gdp_data(self.data)

    def test_nonpositive_or_unreadable_index_is_rejected(self):
        for value, message in (("0", "invalid monthly dates or economic values"), ("-4", "invalid monthly dates or economic values"), ("", "Invalid date or")):
            with self.subTest(value=value):
                self.data["months"][1]["value"] = value
                with self.assertRaisesRegex(ValueError, message):
                    gdp.clean_gdp_data(self.data)

    def test_missing_early_history_is_rejected(self):
        del self.data["months"][0]
        with self.assertRaisesRegex(ValueError, "missing its known history from 1997-01"):
            gdp.clean_gdp_data(self.data)

    def test_unexpected_ons_series_is_rejected(self):
        self.data["description"]["cdid"] = "OTHER"
        with self.assertRaisesRegex(ValueError, "Expected ONS series ECY2"):
            gdp.clean_gdp_data(self.data)

    def test_missing_latest_advertised_month_stops_export(self):
        self.data["months"].pop()
        with TemporaryDirectory() as directory:
            output = Path(directory) / "uk_gdp.csv"
            with patch.dict(gdp.GDP, {"data_file": output}), patch.object(
                gdp, "download_json", return_value=self.data
            ), redirect_stdout(StringIO()) as stdout:
                self.assertEqual(gdp.main(), 1)
            self.assertIn("does not match the latest reference month advertised", stdout.getvalue())
            self.assertFalse(output.exists())
