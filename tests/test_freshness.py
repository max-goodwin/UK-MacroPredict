from datetime import datetime, timezone
import unittest

import pandas as pd

from src.config import CPI
from src.freshness import ons_freshness_report


class FreshnessTests(unittest.TestCase):
    def setUp(self):
        self.latest = pd.Timestamp("2024-05-01")
        self.retrieved = datetime(2024, 6, 20, 10, tzinfo=timezone.utc)
        self.release = {
            "date": "2024 MAY",
            "releaseDate": "2024-06-19T00:00:00.000Z",
            "nextRelease": "17 July 2024",
        }

    def test_previous_month_is_expected_before_next_release(self):
        report = ons_freshness_report(CPI, self.latest, self.retrieved, self.release)
        self.assertEqual(report["latest_observation_date"], "2024-05-01")
        self.assertEqual(report["retrieved_at_utc"], "2024-06-20T10:00:00+00:00")
        self.assertEqual(report["release_date"], "2024-06-19")
        self.assertEqual(report["next_scheduled_release_date"], "2024-07-17")
        self.assertIn("Next scheduled release is pending", report["status"])

    def test_release_day_uses_uk_local_date(self):
        retrieved = datetime(2024, 7, 16, 23, 30, tzinfo=timezone.utc)
        report = ons_freshness_report(CPI, self.latest, retrieved, self.release)
        self.assertIn("Scheduled release date reached", report["status"])

    def test_unknown_schedule_does_not_claim_data_is_outdated(self):
        self.release["nextRelease"] = "To be announced"
        report = ons_freshness_report(CPI, self.latest, self.retrieved, self.release)
        self.assertIsNone(report["next_scheduled_release_date"])
        self.assertIn("Freshness could not be confirmed", report["status"])

    def test_latest_observation_disagrees_with_publisher_metadata(self):
        self.release["date"] = "2024 JUN"
        report = ons_freshness_report(CPI, self.latest, self.retrieved, self.release)
        self.assertEqual(report["advertised_latest_period"], "2024-06")
        self.assertIn("differs from the period advertised by ONS", report["status"])

    def test_inconsistent_schedule_needs_review(self):
        self.release["nextRelease"] = "18 June 2024"
        report = ons_freshness_report(CPI, self.latest, self.retrieved, self.release)
        self.assertIn("release dates are inconsistent", report["status"])
