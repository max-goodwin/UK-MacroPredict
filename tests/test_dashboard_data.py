from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pandas as pd

from src.dashboard_data import (
    INDICATORS, Measure, comparison_value, date_range, freshness_matches,
    range_statistics, read_freshness, read_indicator_csv, release_check_due,
)


class DashboardDataTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.csv = Path(directory.name) / "series.csv"
        self.json = Path(directory.name) / "freshness.json"

    def test_load_sorts_months_and_keeps_derived_blanks(self):
        self.csv.write_text("date,level,growth\n2026-02-01,104,4\n2026-01-01,100,\n")
        frame = read_indicator_csv(self.csv, "date", ("level", "growth"))
        self.assertEqual(frame["level"].tolist(), [100, 104])
        self.assertTrue(pd.isna(frame.iloc[0]["growth"]))

    def test_missing_invalid_and_duplicate_months_are_rejected(self):
        for rows, message in (
            ("2026-01-01,100\n2026-03-01,105", "Missing months: 2026-02"),
            ("2026-01-01,100\n2026-01-30,104", "Duplicate months: 2026-01"),
            ("2026-01-01,inf", "Invalid number"),
            ("2026-01-01,", "Missing observation"),
            ("not-a-date,100", "Invalid date"),
        ):
            with self.subTest(message=message):
                self.csv.write_text(f"date,level\n{rows}\n")
                with self.assertRaisesRegex(ValueError, message):
                    read_indicator_csv(self.csv, "date", ("level",))

    def test_missing_rolling_window_columns_are_rejected(self):
        self.csv.write_text("window_end,rate\n2026-01-31,3.4\n")
        with self.assertRaisesRegex(ValueError, "Missing columns: .*window_start"):
            read_indicator_csv(self.csv, "window_end", ("rate",))

    def test_rolling_period_keeps_original_window_over_new_year(self):
        self.csv.write_text("ons_reference_month,window_start,window_end,rate\n2025-12-01,2025-11-01,2026-01-31,4.7\n")
        frame = read_indicator_csv(self.csv, "window_end", ("rate",))
        self.assertEqual(INDICATORS["unemployment"].period_label(frame.iloc[0]), "Nov 2025–Jan 2026")

    def test_bank_month_end_rejects_a_future_source_date(self):
        self.csv.write_text("date,source_observation_date,bank_rate_pct\n2026-01-31,2026-02-02,4.0\n")
        with self.assertRaisesRegex(ValueError, "uses a later observation"):
            read_indicator_csv(self.csv, "date", ("bank_rate_pct",))

    def test_comparisons_use_correct_units_and_precomputed_growth(self):
        cpi = pd.DataFrame({"inflation_rate": [2.5, 3.0]})
        retail = pd.DataFrame({"retail_sales_volume_index": [90, 95], "month_on_month_growth_pct": [None, 5.55]})
        self.assertEqual(comparison_value(INDICATORS["cpi"], cpi), 0.5)
        self.assertEqual(comparison_value(INDICATORS["retail"], retail), 5.55)
        self.assertEqual(Measure("", "", "bp", 0).format(25, signed=True), "+25 bp")

    def test_range_is_anchored_to_available_data_and_stats_exclude_blanks(self):
        frame = pd.DataFrame({"date": pd.to_datetime(["2000-01-01", "2001-01-01", "2001-02-01", "2002-01-01"]),
                              "growth": [99.0, None, 2.0, 6.0]})
        visible = date_range(frame, "date", 1)
        self.assertEqual(len(visible), 3)
        self.assertEqual(range_statistics(visible, Measure("growth", "Growth")),
                         {"Observations": 2, "Mean": 4, "Median": 4, "Minimum": 2, "Maximum": 6})

    def test_freshness_uses_original_labour_label_and_range(self):
        meta = {"series_id": "MGSX", "latest_observation_date": "2026-09-01",
                "latest_window_start": "2026-08-01", "latest_window_end": "2026-10-31"}
        latest = {"ons_reference_month": pd.Timestamp("2026-09-01"), "window_start": pd.Timestamp("2026-08-01"),
                  "window_end": pd.Timestamp("2026-10-31")}
        self.assertTrue(freshness_matches(meta, INDICATORS["unemployment"], latest))
        self.assertFalse(freshness_matches(dict(meta, latest_observation_date="2026-10-01"), INDICATORS["unemployment"], latest))

    def test_freshness_date_requires_timezone_and_checks_the_saved_schedule(self):
        meta = {"status": "Matches the source", "retrieved_at_utc": "2026-12-20"}
        self.json.write_text(json.dumps(meta))
        with self.assertRaisesRegex(ValueError, "invalid retrieval timestamp"):
            read_freshness(self.json)
        meta.update(retrieved_at_utc="2026-12-20T14:23:37+00:00", next_scheduled_decision="2027-02-04")
        self.json.write_text(json.dumps(meta))
        loaded = read_freshness(self.json)
        self.assertFalse(release_check_due(loaded, date(2027, 2, 3)))
        self.assertTrue(release_check_due(loaded, date(2027, 2, 4)))
