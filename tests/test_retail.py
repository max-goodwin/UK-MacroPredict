from datetime import datetime, timezone
import unittest

import pandas as pd

from src.config import RETAIL
from src.observations import prepare_ons_series
from src.retail import INDEX_COLUMN, analyse_retail_sales
from src.series_stats import ANNUAL_GROWTH, MONTHLY_GROWTH, ROLLING_GROWTH, ROLLING_INDEX


class RetailTests(unittest.TestCase):
    def test_growth_uses_single_period_levels_and_two_full_rolling_windows(self):
        values = [100] * 10 + [110, 120, 130]
        df = pd.DataFrame({"date": pd.date_range("1996-01-01", periods=len(values), freq="MS"), INDEX_COLUMN: values})
        calculated = analyse_retail_sales(df)
        latest = calculated.iloc[-1]
        self.assertAlmostEqual(latest[MONTHLY_GROWTH], (130 / 120 - 1) * 100)
        self.assertAlmostEqual(latest[ANNUAL_GROWTH], 30)
        self.assertAlmostEqual(latest[ROLLING_INDEX], 120)
        self.assertAlmostEqual(latest[ROLLING_GROWTH], 20)
        self.assertTrue(calculated[ANNUAL_GROWTH].iloc[:12].isna().all())
        self.assertTrue(calculated[ROLLING_GROWTH].iloc[:5].isna().all())

    def test_retail_rejects_nominal_series_and_monthly_gaps(self):
        payload = {
            "description": {"cdid": "J5C4", "datasetId": "DRSI", "date": "1996 MAR", "title": "RSI:Volume Seasonally Adjusted:All Retailers inc fuel:All Business Index", "unit": "Index, base year = 100"},
            "months": [{"date": "1996 JAN", "value": "58"}, {"date": "1996 MAR", "value": "59"}],
        }
        retrieved = datetime(2026, 12, 20, tzinfo=timezone.utc)
        with self.assertRaisesRegex(ValueError, "Expected ONS series J5EK"):
            prepare_ons_series(payload, RETAIL, retrieved)
        payload["description"]["cdid"] = "J5EK"
        with self.assertRaisesRegex(ValueError, "Missing months: 1996-02"):
            prepare_ons_series(payload, RETAIL, retrieved)

    def test_retail_rejects_nonpositive_index(self):
        with self.assertRaisesRegex(ValueError, "must be positive"):
            analyse_retail_sales(pd.DataFrame({INDEX_COLUMN: [58, 0]}))
