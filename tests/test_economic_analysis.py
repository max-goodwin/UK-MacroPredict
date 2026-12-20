import unittest

import pandas as pd

from src.economic_analysis import (
    build_monthly_dataset, correlation_matrix, dataset_metadata, lagged_correlations,
    pair_correlation, paired_months, rolling_correlations,
)


def monthly_frame(start, **columns):
    length = len(next(iter(columns.values())))
    return pd.DataFrame(columns, index=pd.period_range(start, periods=length, freq="M"))


class DatasetAlignmentTests(unittest.TestCase):
    def test_labour_windows_align_on_end_month_and_preserve_source_labels(self):
        unemployment = pd.DataFrame({
            "ons_reference_month": pd.to_datetime(["2025-12-01"]),
            "window_start": pd.to_datetime(["2025-11-01"]),
            "window_end": pd.to_datetime(["2026-01-31"]), "unemployment_rate_pct": [4.7],
        })
        wages = pd.DataFrame({
            "ons_reference_month": pd.to_datetime(["2026-01-01"]),
            "window_start": pd.to_datetime(["2025-11-01"]),
            "window_end": pd.to_datetime(["2026-01-31"]), "nominal_regular_pay_growth_pct": [3.4],
        })
        bank = pd.DataFrame({
            "date": pd.to_datetime(["2025-12-31", "2026-01-31"]),
            "source_observation_date": pd.to_datetime(["2025-12-31", "2026-01-30"]),
            "bank_rate_pct": [3.75, 4.0],
        })
        result = build_monthly_dataset({"unemployment": unemployment, "wages": wages, "bank": bank})
        latest = result.loc["2026-01"]
        self.assertEqual(latest["unemployment_observation_date"], pd.Timestamp("2025-12-01"))
        self.assertEqual(latest["unemployment_window_end"], pd.Timestamp("2026-01-31"))
        self.assertEqual(latest["bank_source_observation_date"], pd.Timestamp("2026-01-30"))
        self.assertEqual(latest["pay_growth_yoy_pct"], 3.4)
        self.assertTrue(pd.isna(result.loc["2025-12", "unemployment_rate_pct"]))

    def test_transformations_use_calendar_year_lags_and_keep_gaps(self):
        dates = pd.date_range("2024-01-01", "2025-03-01", freq="MS")
        gdp = pd.DataFrame({"date": dates, "real_gdp_index": range(100, 115)}).drop(index=1)
        retail = pd.DataFrame({"date": dates, "retail_sales_volume_index": range(200, 215)})
        bank = pd.DataFrame({"date": dates, "source_observation_date": dates, "bank_rate_pct": range(1, 16)})
        result = build_monthly_dataset({"gdp": gdp, "retail": retail, "bank": bank})
        self.assertEqual(len(result), 15)
        self.assertAlmostEqual(result.loc["2025-01", "gdp_growth_yoy_pct"], 12)
        self.assertAlmostEqual(result.loc["2025-01", "retail_growth_yoy_pct"], 6)
        self.assertAlmostEqual(result.loc["2025-01", "bank_rate_change_yoy_pp"], 12)
        self.assertTrue(pd.isna(result.loc["2025-02", "gdp_growth_yoy_pct"]))
        self.assertTrue(pd.isna(result.loc["2024-02", "real_gdp_index"]))
        self.assertTrue(pd.isna(result.loc["2024-12", "retail_growth_yoy_pct"]))

    def test_unemployment_change_is_in_percentage_points_over_twelve_months(self):
        starts = pd.date_range("2024-01-01", periods=13, freq="MS")
        unemployment = pd.DataFrame({
            "window_start": starts, "ons_reference_month": starts + pd.offsets.MonthBegin(1),
            "window_end": starts + pd.offsets.MonthEnd(3), "unemployment_rate_pct": [4.0] * 12 + [4.6],
        })
        result = build_monthly_dataset({"unemployment": unemployment})
        self.assertAlmostEqual(result.loc["2025-03", "unemployment_change_yoy_pp"], 0.6)
        self.assertTrue(pd.isna(result.loc["2025-02", "unemployment_change_yoy_pp"]))

    def test_duplicate_reference_months_are_rejected(self):
        cpi = pd.DataFrame({"date": pd.to_datetime(["2026-01-01", "2026-01-31"]), "inflation_rate": [2, 3]})
        with self.assertRaisesRegex(ValueError, "duplicate reference months"):
            build_monthly_dataset({"cpi": cpi})

    def test_metadata_keeps_original_units_geography_and_vintage_caveat(self):
        snapshot = {"retrieved_at_utc": "2026-12-20T14:23:35+00:00"}
        meta = dataset_metadata({"wages": snapshot})
        self.assertFalse(meta["point_in_time_available"])
        self.assertEqual(meta["sources"]["wages"]["geography"], "Great Britain")
        self.assertEqual(meta["sources"]["wages"]["saved_freshness_report"], snapshot)
        self.assertEqual(meta["sources"]["bank"]["analysis_unit"], "pp")


class CorrelationTests(unittest.TestCase):
    def test_spearman_ranks_complete_pairs_and_handles_ties(self):
        pairs = pd.DataFrame({"x": [1, 2, 3, 5], "y": [2, None, 1, 3]})
        coefficient, count = pair_correlation(pairs, "Spearman")
        self.assertAlmostEqual(coefficient, 0.5)
        self.assertEqual(count, 3)
        tied = pd.DataFrame({"x": [1, 2, 2, 4], "y": [4, 2, 2, 1]})
        self.assertAlmostEqual(pair_correlation(tied, "Spearman")[0], -1)

    def test_matrix_is_pairwise_and_constant_or_small_samples_are_undefined(self):
        frame = monthly_frame("2020-01", a=[1, 2, 3, 4], b=[5, 3, 1, None], c=[1, 1, 1, 1], d=[2, None, 3, None])
        r, n = correlation_matrix(frame, "Pearson")
        self.assertAlmostEqual(r.loc["a", "b"], -1)
        self.assertEqual(n.loc["a", "b"], n.loc["b", "a"])
        self.assertEqual(n.loc["b", "b"], 3)
        self.assertEqual(n.loc["a", "d"], 2)
        self.assertTrue(pd.isna(r.loc["a", "d"]))
        self.assertTrue(pd.isna(r.loc["a", "c"]))

    def test_positive_lag_means_x_earlier_and_does_not_jump_gaps(self):
        frame = monthly_frame("2020-01", x=[9, 1, 4, 2, 5], y=[0, 0, 2, 8, 4]).drop(pd.Period("2020-02"))
        pairs = paired_months(frame, "x", "y", lag=1)
        self.assertEqual(list(pairs.index.astype(str)), ["2020-04", "2020-05"])
        self.assertEqual(list(pairs["x_month"].astype(str)), ["2020-03", "2020-04"])
        self.assertEqual(pairs["x"].tolist(), [4, 2])
        self.assertEqual(pairs["y"].tolist(), [8, 4])

    def test_all_25_lags_and_known_leading_relationship(self):
        frame = monthly_frame("2020-01", x=[2, 6, 1, 8, 3], y=[20, 4, 12, 2, 16])
        results = lagged_correlations(frame, "x", "y", "Pearson")
        self.assertEqual(results.index.tolist(), list(range(25)))
        self.assertAlmostEqual(results.loc[1, "correlation"], 1)
        self.assertEqual(results.loc[1, "pairs"], 4)
        self.assertEqual(results.loc[24, "pairs"], 0)

    def test_rolling_windows_use_calendar_months_with_pair_counts(self):
        frame = monthly_frame("2020-01", x=[1, 2, None, 4, 5], y=[2, 4, 6, 8, 10])
        pairs = paired_months(frame, "x", "y")
        results = rolling_correlations(pairs, frame.index, 3, "Spearman")
        self.assertEqual(list(results.index.astype(str)), ["2020-03", "2020-04", "2020-05"])
        self.assertEqual(results["pairs"].tolist(), [2, 2, 2])
        self.assertTrue(results["correlation"].isna().all())
        longer = rolling_correlations(pairs, frame.index, 4, "Spearman")
        self.assertAlmostEqual(longer.iloc[0]["correlation"], 1)
        self.assertEqual(longer.iloc[0]["pairs"], 3)
