"""Check the GDP target, release timing and direct forecast horizons."""

import unittest

import numpy as np
import pandas as pd

from src.economic_analysis import build_monthly_dataset
from src.forecast_data import GDP, ForecastData, month_ends
from src.forecast_engine import HORIZONS, latest_forecasts, walk_forward


def gdp_data(start, end):
    dates = pd.date_range(start, end, freq="MS")
    # Use clearly distinct GDP levels, GDP growth and CPI in the synthetic fixture.
    time = np.arange(len(dates))
    gdp = pd.DataFrame({"date": dates, "real_gdp_index": 100 + time * 0.1 + np.sin(time / 6)})
    frame = build_monthly_dataset({"gdp": gdp})
    frame["cpi_inflation_yoy_pct"] = 10 + np.sin(time / 4)
    frame["unemployment_change_yoy_pp"] = np.sin(time / 3)
    frame["pay_growth_yoy_pct"] = np.sin(time / 5)
    frame["bank_rate_change_yoy_pp"] = np.sin(time / 7)
    frame["retail_growth_yoy_pct"] = np.sin(time / 8)
    return frame


class GDPForecastTests(unittest.TestCase):
    def test_target_is_year_over_year_real_index_growth(self):
        frame = gdp_data("2023-01-01", "2025-01-01")
        data = ForecastData.from_observations(frame, {}, GDP)
        self.assertTrue(pd.isna(data.target.loc["2023-12"]))
        growth = 100 * (frame.loc["2025-01", "real_gdp_index"] / frame.loc["2024-01", "real_gdp_index"] - 1)
        self.assertAlmostEqual(data.target.loc["2025-01"], growth)

    def test_gdp_target_and_lag_both_respect_reported_release(self):
        frame = gdp_data("2023-01-01", "2025-01-01")
        report = {"latest_observation_period": "2025-01", "release_date": "2025-03-14"}
        data = ForecastData.from_observations(frame, {"sources": {"gdp": {"saved_freshness_report": report}}}, GDP)
        before, on_release = pd.to_datetime(["2025-03-13", "2025-03-14"])
        values = data.features_at([before, on_release])["gdp_growth_lag_2"]
        self.assertTrue(pd.isna(values.iloc[0]))
        self.assertAlmostEqual(values.iloc[1], data.target.loc["2025-01"])
        self.assertEqual(str(data.known_targets(before).index[-1]), "2024-12")
        self.assertEqual(str(data.known_targets(on_release).index[-1]), "2025-01")

    def test_unreleased_gdp_cannot_enter_training_or_features(self):
        frame = gdp_data("2015-01-01", "2025-06-01")
        cutoff = pd.Timestamp("2025-04-30")
        base = ForecastData.from_observations(frame, {}, GDP)
        changed = frame.copy()
        changed.loc["2025-03":, "gdp_growth_yoy_pct"] = 1000
        shock = ForecastData.from_observations(changed, {}, GDP)
        month_end = month_ends(frame.index)
        pd.testing.assert_frame_equal(base.features_at([cutoff]), shock.features_at([cutoff]))
        for horizon in HORIZONS:
            with self.subTest(horizon=horizon):
                baseline_rows = base.supervised_rows(base.features_at(month_end), horizon, cutoff)
                changed_rows = shock.supervised_rows(shock.features_at(month_end), horizon, cutoff)
                pd.testing.assert_frame_equal(baseline_rows, changed_rows)
                self.assertEqual(baseline_rows.index[-1].to_period("M") + horizon, pd.Period("2025-02"))

    def test_gdp_live_forecasts_use_gdp_persistence_and_direct_horizons(self):
        frame = gdp_data("2005-01-01", "2025-04-01")
        data = ForecastData.from_observations(frame, {}, GDP)
        historical = data.features_at(month_ends(frame.index))
        selections = {h: {"selected_model": "persistence", "ridge_alpha": 1.0} for h in HORIZONS}
        forecasts, fitted, features = latest_forecasts(data, historical, pd.Timestamp("2025-04-30"), selections)
        selected = forecasts[forecasts["selected_on_validation"]]
        self.assertEqual(selected["target_month"].tolist(), ["2025-05", "2025-07", "2025-10", "2026-04"])
        self.assertTrue(selected["latest_gdp_growth_reference_month"].eq("2025-02").all())
        self.assertTrue(selected["forecast_gdp_growth_pct"].eq(data.target.loc["2025-02"]).all())
        self.assertEqual(set(fitted[1]["autoregression"]["coefficients"]), {f.name for f in GDP.autoregressive_features})
        self.assertEqual(features["cpi_lag_1"]["reference_month"], "2025-03")

    def test_gdp_backtest_labels_match_the_target_on_shared_origins(self):
        frame = gdp_data("2005-01-01", "2025-06-01")
        data = ForecastData.from_observations(frame, {}, GDP)
        past = data.features_at(month_ends(frame.index))
        rows = walk_forward(data, past, 3, pd.Timestamp("2024-01-01"), pd.Timestamp("2025-03-31"), (1.0,))
        self.assertEqual(len(set(rows.groupby("model")["origin_date"].apply(tuple))), 1)
        self.assertEqual(rows["target_month"].max(), "2025-01")
        for row in rows.itertuples():
            self.assertAlmostEqual(row.actual_gdp_growth_pct, data.target.loc[row.target_month])
            self.assertLessEqual(row.target_available_on, "2025-03-31")


if __name__ == "__main__":
    unittest.main()
