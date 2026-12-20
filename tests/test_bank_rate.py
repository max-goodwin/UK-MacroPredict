from datetime import date, datetime, timezone
import unittest

import pandas as pd

from src.bank_rate import RATE, REAL_RATE, add_real_rate, build_month_end_rates, read_boe_rates
from src.freshness import bank_policy_metadata, bank_rate_freshness


class BankRateTests(unittest.TestCase):
    def setUp(self):
        self.daily = read_boe_rates(
            "DATE,IUDBEDR\n30 Jan 2026,4\n02 Feb 2026,4.25\n27 Feb 2026,4.25\n02 Mar 2026,4\n",
            "IUDBEDR",
        )
        self.official = read_boe_rates(
            "DATE,IUMBEDR\n31 Jan 2026,4\n28 Feb 2026,4.25\n31 Mar 2026,4\n",
            "IUMBEDR",
        )

    def test_uses_prior_observation_on_weekends_and_excludes_open_month(self):
        result = build_month_end_rates(self.daily, self.official, as_of=date(2026, 3, 20))
        self.assertEqual(list(result[RATE]), [4, 4.25])
        self.assertEqual(result.iloc[0]["source_observation_date"], pd.Timestamp("2026-01-30"))
        self.assertEqual(result.iloc[1]["source_observation_date"], pd.Timestamp("2026-02-27"))
        self.assertTrue(pd.isna(result.iloc[0]["change_bp"]))
        self.assertEqual(result.iloc[1]["change_pp"], 0.25)
        self.assertEqual(result.iloc[1]["change_bp"], 25)

    def test_uses_exact_month_end_if_available(self):
        observed = self.daily.copy()
        observed.loc[0, "date"] = pd.Timestamp("2026-01-31")
        result = build_month_end_rates(observed, self.official, as_of=date(2026, 3, 20))
        self.assertEqual(result.iloc[0]["source_observation_date"], pd.Timestamp("2026-01-31"))

    def test_early_month_end_is_omitted_until_the_following_day(self):
        result = build_month_end_rates(self.daily.iloc[:3], self.official, as_of=date(2026, 2, 28))
        self.assertEqual(list(result["date"]), [pd.Timestamp("2026-01-31")])

    def test_disagreement_with_official_month_end_is_rejected(self):
        self.official.loc[0, RATE] = 4.25
        with self.assertRaisesRegex(ValueError, "differ from the official"):
            build_month_end_rates(self.daily, self.official, as_of=date(2026, 3, 20))

    def test_duplicate_missing_and_wrong_series_rows_rejected(self):
        for rows, message in (
            ("DATE,IUDBEDR\n30 Jan 2026,4\n30 Jan 2026,4\n", "Duplicate dates"),
            ("DATE,IUDBEDR\n30 Jan 2026,\n", "Invalid date or Bank Rate"),
            ("DATE,OTHER\n30 Jan 2026,4\n", "did not contain IUDBEDR"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                read_boe_rates(rows, "IUDBEDR")

    def test_real_rate_uses_only_cpi_with_the_same_reference_month(self):
        monthly = build_month_end_rates(self.daily, self.official, as_of=date(2026, 3, 20))
        cpi = pd.DataFrame({"date": pd.to_datetime(["2026-01-01", "2026-03-01"]), "inflation_rate": [2.0, 3.0]})
        result = add_real_rate(monthly, cpi)
        self.assertAlmostEqual(result.iloc[0][REAL_RATE], (1.04 / 1.02 - 1) * 100)
        self.assertTrue(pd.isna(result.iloc[1][REAL_RATE]))

    def test_policy_freshness_distinguishes_hold_from_new_decision_due(self):
        policy = bank_policy_metadata(
            '<h2>Current Bank Rate <span class="stat-figure">4%</span></h2>'
            '<p>Next due: 4 February 2027</p><p>Published on 17 December 2026</p>'
        )
        latest = date(2026, 12, 17)
        fresh = bank_rate_freshness(latest, 4, datetime(2026, 12, 20, tzinfo=timezone.utc), policy, "Europe/London")
        due = bank_rate_freshness(latest, 4, datetime(2027, 2, 4, tzinfo=timezone.utc), policy, "Europe/London")
        disagreement = bank_rate_freshness(latest, 3.75, datetime(2026, 12, 20, tzinfo=timezone.utc), policy, "Europe/London")
        self.assertIn("pending", fresh["status"])
        self.assertIn("decision date reached", due["status"])
        self.assertIn("differs", disagreement["status"])

    def test_unchanged_policy_rate_does_not_hide_delayed_daily_data(self):
        policy = {"advertised_current_rate_pct": 4, "next_scheduled_decision": "4 February 2027",
                  "latest_decision_published": "10 December 2026"}
        report = bank_rate_freshness(date(2026, 12, 10), 4, datetime(2026, 12, 21, tzinfo=timezone.utc),
                                     policy, "Europe/London")
        self.assertEqual(report["elapsed_weekdays_since_daily_observation"], 6)
        self.assertIn("Check the Bank's data feed", report["status"])
