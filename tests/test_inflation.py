from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from statistics import stdev
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd

from src import analysis
from src.main import clean_inflation_data


class CleanInflationTests(unittest.TestCase):
    def setUp(self):
        # Synthetic records cover the collection script's 300-month minimum.
        months = pd.date_range("2000-01-01", periods=300, freq="MS")
        self.rows = [
            {"year": str(date.year), "month": date.strftime("%B"), "value": "2.5"}
            for date in months
        ]

    def test_full_month_names_and_numeric_rates(self):
        self.rows[0]["value"] = "-0.5"
        with redirect_stdout(StringIO()):
            cleaned = clean_inflation_data({"months": self.rows[::-1]})
        self.assertEqual(cleaned.columns.tolist(), ["date", "inflation_rate"])
        self.assertEqual(len(cleaned), 300)
        self.assertTrue(cleaned["date"].is_monotonic_increasing)
        self.assertEqual(cleaned.iloc[0]["date"], pd.Timestamp("2000-01-01"))
        self.assertEqual(cleaned.iloc[0]["inflation_rate"], -0.5)
        self.assertEqual(cleaned.iloc[-1]["date"], pd.Timestamp("2024-12-01"))

    def test_abbreviated_month_names(self):
        self.rows[0]["month"] = "Jan"
        with redirect_stdout(StringIO()):
            cleaned = clean_inflation_data({"months": self.rows})
        self.assertEqual(cleaned.iloc[0]["date"], pd.Timestamp("2000-01-01"))

    def test_date_field_without_year_and_month_fields(self):
        months = pd.date_range("2000-01-01", periods=300, freq="MS")
        rows = [{"date": date.strftime("%Y %b"), "value": "2.5"} for date in months]
        rows[1]["date"] = "2000-02-01"
        with redirect_stdout(StringIO()):
            cleaned = clean_inflation_data({"months": rows})
        self.assertEqual(cleaned["date"].tolist(), list(months))

    def test_invalid_date_fails(self):
        self.rows[-1]["month"] = "invalid"
        with self.assertRaisesRegex(ValueError, "Invalid date or inflation rate"):
            clean_inflation_data({"months": self.rows})

    def test_invalid_rates_fail(self):
        for value in ("", "invalid", "inf", "-inf"):
            with self.subTest(value=value):
                self.rows[-1]["value"] = value
                with self.assertRaisesRegex(ValueError, "Invalid date or inflation rate"):
                    clean_inflation_data({"months": self.rows})

    def test_missing_month_fails(self):
        del self.rows[1]
        with self.assertRaisesRegex(ValueError, "Missing months: 2000-02"):
            clean_inflation_data({"months": self.rows})

    def test_duplicate_and_missing_months_fail_with_same_row_count(self):
        self.rows[1] = self.rows[0].copy()
        with self.assertRaisesRegex(ValueError, "Duplicate months: 2000-01.*Missing months: 2000-02"):
            clean_inflation_data({"months": self.rows})

    def test_different_days_in_same_month_are_duplicates(self):
        months = pd.date_range("2000-01-01", periods=300, freq="MS")
        rows = [{"date": date.strftime("%Y-%m-%d"), "value": "2.5"} for date in months]
        rows.append({"date": "2000-01-15", "value": "2.5"})
        with self.assertRaisesRegex(ValueError, "Duplicate months: 2000-01"):
            clean_inflation_data({"months": rows})

    def test_empty_or_short_response_fails(self):
        with self.assertRaisesRegex(ValueError, "No monthly observations"):
            clean_inflation_data({"months": []})
        with self.assertRaisesRegex(ValueError, "Expected at least 300"):
            clean_inflation_data({"months": self.rows[:24]})


class InflationAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.df = pd.DataFrame({
            "date": pd.date_range("2000-01-01", periods=13, freq="MS"),
            "inflation_rate": range(1, 14),
        })

    def test_moving_average_windows_and_change_labels(self):
        output = StringIO()
        with redirect_stdout(output):
            result = analysis.calculate_trends(self.df)

        for column, window, expected in (
            ("three_month_average", 3, 12),
            ("six_month_average", 6, 10.5),
            ("twelve_month_average", 12, 7.5),
        ):
            with self.subTest(window=window):
                self.assertTrue(result[column].iloc[:window - 1].isna().all())
                self.assertEqual(result[column].iloc[window - 1], (1 + window) / 2)
                self.assertEqual(result[column].iloc[-1], expected)

        self.assertIn("January 2001): 13.00%", output.getvalue())
        self.assertIn("December 2000): 12.00%", output.getvalue())
        self.assertIn("Monthly change in the annual rate: +1.00 percentage points", output.getvalue())
        self.assertIn("latest rate minus target): +11.00 percentage points", output.getvalue())

    def test_historical_statistics_and_extreme_dates(self):
        output = StringIO()
        with redirect_stdout(output):
            analysis.calculate_statistics(self.df)

        self.assertIn("Historical mean annual CPI inflation: 7.00%", output.getvalue())
        self.assertIn("Historical median annual CPI inflation: 7.00%", output.getvalue())
        self.assertIn(f"(sample): {stdev(range(1, 14)):.2f} percentage points", output.getvalue())
        self.assertIn("13.00% (January 2001)", output.getvalue())
        self.assertIn("1.00% (January 2000)", output.getvalue())

    def test_analysis_rejects_a_saved_csv_with_a_gap(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "uk_inflation.csv"
            self.df.drop(index=1).to_csv(path, index=False)
            with patch.object(analysis, "DATA_FILE", path), redirect_stdout(StringIO()):
                with self.assertRaisesRegex(ValueError, "Missing months: 2000-02"):
                    analysis.main()
            self.assertFalse(path.with_name("uk_inflation_analysis.csv").exists())
