"""Offline tests with synthetic inputs for forecast timing and model evaluation."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from src.economic_analysis import MEASURES
from src.forecast_data import CPI_FEATURES, FEATURES, INFLATION, ForecastData, month_ends, read_inputs
from src.forecast_models import error_metrics, regression_forecast
from src.forecast_engine import (
    EVALUATION_START,
    HORIZONS,
    MODEL_NAMES,
    VALIDATION_CUTOFF,
    evaluate,
    latest_forecasts,
    walk_forward,
)


def observations(start, end):
    months = pd.period_range(start, end, freq="M")
    time = np.arange(len(months))
    return pd.DataFrame({
        measure.column: 2 + np.sin(time / 12 + i) + time / 100
        for i, measure in enumerate(MEASURES.values())
    }, index=months)


class ForecastDataTests(unittest.TestCase):
    def test_reader_preserves_missing_months_and_rejects_duplicates(self):
        with TemporaryDirectory() as directory:
            dataset = Path(directory) / "series.csv"
            metadata = Path(directory) / "metadata.json"
            metadata.write_text("{}", encoding="utf-8")
            frame = observations("2020-01", "2020-03").iloc[[0, 2]]
            frame.rename_axis("reference_month").to_csv(dataset)
            parsed, _ = read_inputs(dataset, metadata)
            self.assertTrue(parsed.loc["2020-02"].isna().all())
            pd.concat([frame, frame]).rename_axis("reference_month").to_csv(dataset)
            with self.assertRaisesRegex(ValueError, "unique reference months"):
                read_inputs(dataset, metadata)

    def test_latest_releases_match_reference_and_labour_window_end(self):
        frame = observations("2023-12", "2024-03")
        metadata = {"sources": {
            "unemployment": {"saved_freshness_report": {
                "latest_observation_period": "2024-02",
                "latest_window_end": "2024-03-31",
                "release_date": "2024-05-14",
            }},
            "gdp": {"saved_freshness_report": {
                "latest_observation_period": "2024-02",
                "release_date": "2024-04-12",
            }},
        }}
        data = ForecastData.from_observations(frame, metadata)
        self.assertEqual(data.available_on.loc["2024-03", "unemployment"], pd.Timestamp("2024-05-14"))
        self.assertEqual(data.available_on.loc["2024-03", "gdp"], pd.Timestamp("2024-05-31"))
        rows = data.features_at(pd.to_datetime(["2024-05-13", "2024-05-14"]))
        self.assertTrue(pd.isna(rows.iloc[0]["unemployment_change_lag_2"]))
        self.assertEqual(rows.iloc[1]["unemployment_change_lag_2"], frame.loc["2024-03", "unemployment_change_yoy_pp"])

    def test_recorded_release_later_than_assumption_blocks_feature(self):
        frame = observations("2023-12", "2024-03")
        metadata = {"sources": {"cpi": {"saved_freshness_report": {
            "latest_observation_period": "2024-03", "release_date": "2024-05-01"
        }}}}
        data = ForecastData.from_observations(frame, metadata)
        row = data.features_at([pd.Timestamp("2024-04-30")]).iloc[0]
        self.assertTrue(pd.isna(row["cpi_lag_1"]))
        self.assertEqual(str(data.known_targets(pd.Timestamp("2024-04-30")).index[-1]), "2024-02")

    def test_features_do_not_fill_missing_observations_or_use_later_months(self):
        frame = observations("2022-01", "2024-04")
        frame.loc["2024-01", "gdp_growth_yoy_pct"] = np.nan
        origin = pd.Timestamp("2024-03-31")
        first = ForecastData.from_observations(frame, {}).features_at([origin])
        frame.loc["2024-03":, :] = 999
        second = ForecastData.from_observations(frame, {}).features_at([origin])
        pd.testing.assert_frame_equal(first, second)
        self.assertTrue(pd.isna(first.iloc[0]["gdp_growth_lag_2"]))
        self.assertEqual(first.iloc[0]["cpi_lag_1"], frame.loc["2024-02", "cpi_inflation_yoy_pct"])

    def test_training_targets_are_exact_horizons_and_published_by_cutoff(self):
        frame = observations("2019-01", "2024-12")
        data = ForecastData.from_observations(frame, {})
        historical = data.features_at(month_ends(frame.index))
        cutoff = pd.Timestamp("2024-04-30")
        for horizon in HORIZONS:
            with self.subTest(horizon=horizon):
                rows = data.supervised_rows(historical, horizon, cutoff)
                self.assertEqual(rows.index[-1].to_period("M") + horizon, pd.Period("2024-03", freq="M"))
                self.assertEqual(rows["target"].iloc[-1], frame.loc["2024-03", "cpi_inflation_yoy_pct"])
                self.assertTrue((rows.index < cutoff).all())

    def test_training_excludes_future_cpi_values_and_feature_releases(self):
        frame = observations("2015-01", "2024-12")
        origin = pd.Timestamp("2024-04-25")
        dates = month_ends(frame.index)
        old = ForecastData.from_observations(frame, {})
        frame.loc["2024-03":, :] = 10000  # March CPI is assumed unreleased on 25 April.
        new = ForecastData.from_observations(frame, {})
        pd.testing.assert_series_equal(old.known_targets(origin), new.known_targets(origin))
        pd.testing.assert_frame_equal(
            old.supervised_rows(old.features_at(dates), 3, origin),
            new.supervised_rows(new.features_at(dates), 3, origin),
        )


class ForecastModelTests(unittest.TestCase):
    def test_ridge_uses_training_only_scaling_and_leaves_intercept_unpenalised(self):
        feature = CPI_FEATURES[0]
        x = np.tile([0.0, 2.0], 30)
        training = pd.DataFrame({feature.name: x, "target": 4 + 2 * x})
        current = pd.Series({feature.name: 50.0})
        fit = regression_forecast(training, current, (feature,), alpha=60)
        self.assertAlmostEqual(fit.value, 55)
        self.assertAlmostEqual(fit.intercept, 5)
        self.assertAlmostEqual(fit.coefficients[feature.name], 1)

    def test_regression_handles_constant_columns_and_incomplete_prediction(self):
        training = pd.DataFrame({feature.name: np.ones(60) for feature in CPI_FEATURES})
        training["target"] = 4
        current = training.iloc[0].copy()
        fit = regression_forecast(training, current, CPI_FEATURES)
        self.assertAlmostEqual(fit.value, 4)
        current[CPI_FEATURES[0].name] = np.nan
        self.assertIsNone(regression_forecast(training, current, CPI_FEATURES))

    def test_metrics_signed_error_and_zero_baseline(self):
        result = error_metrics([2, 6], [3, 3], persistence_mae=4)
        self.assertEqual(result["n_forecasts"], 2)
        self.assertEqual(result["mae_pp"], 2)
        self.assertAlmostEqual(result["rmse_pp"], np.sqrt(5))
        self.assertEqual(result["mean_forecast_error_pp"], 1)
        self.assertEqual(result["mae_improvement_vs_persistence_pct"], 50)
        self.assertIsNone(error_metrics([3], [3], persistence_mae=0)["mae_improvement_vs_persistence_pct"])


class WalkForwardTests(unittest.TestCase):
    def test_backtest_uses_same_origins_and_training_expands(self):
        data = ForecastData.from_observations(observations("2005-01", "2021-01"), {})
        historical = data.features_at(month_ends(data.observations.index))
        start = pd.Timestamp("2018-01-01")
        result = walk_forward(data, historical, 3, start, VALIDATION_CUTOFF, (1.0,))
        origins = result.groupby("model")["origin_date"].apply(tuple)
        self.assertEqual(len(set(origins)), 1)
        self.assertTrue((pd.to_datetime(result["target_available_on"]) <= VALIDATION_CUTOFF).all())
        self.assertEqual(set(result["model"]), set(MODEL_NAMES))
        for _, rows in result.groupby("model"):
            self.assertTrue(rows["training_observations"].is_monotonic_increasing)
        self.assertEqual(result["target_month"].max(), "2019-11")

    def test_final_outcomes_do_not_choose_a_model_or_penalty(self):
        def backtest_fixture(data, historical, horizon, start, cutoff, alphas):
            validation = start < EVALUATION_START
            return pd.DataFrame([
                {"model": model, "ridge_alpha": alpha, "origin_date": start.date().isoformat(),
                 "actual_cpi_pct": 0.0, "forecast_cpi_pct": error, "error_pp": error}
                for model, alpha, error in [
                    ("persistence", None, 2 if validation else 0.1),
                    ("historical_mean", None, 3),
                    ("autoregression", None, 2),
                    *[("ridge", a, abs(a - 10) + (1 if validation else 50)) for a in alphas],
                ]
            ])

        with patch("src.forecast_engine.walk_forward", side_effect=backtest_fixture) as mocked:
            _, _, choices = evaluate(SimpleNamespace(spec=INFLATION), None, pd.Timestamp("2024-12-31"))
        for choice in choices.values():
            self.assertEqual(choice["selected_model"], "ridge")
            self.assertEqual(choice["ridge_alpha"], 10)
        for validation, final in zip(mocked.call_args_list[::2], mocked.call_args_list[1::2]):
            self.assertEqual(validation.args[4], VALIDATION_CUTOFF)
            self.assertEqual(final.args[3], EVALUATION_START)
            self.assertEqual(final.args[5], (10.0,))

    def test_live_horizons_target_origin_month_plus_exact_offset(self):
        data = ForecastData.from_observations(observations("2005-01", "2024-03"), {})
        historical = data.features_at(month_ends(data.observations.index))
        choices = {horizon: {"selected_model": "persistence", "ridge_alpha": 1.0} for horizon in HORIZONS}
        results, _, features = latest_forecasts(data, historical, pd.Timestamp("2024-03-31"), choices)
        selected = results[results["selected_on_validation"]]
        self.assertEqual(selected["target_month"].tolist(), ["2024-04", "2024-06", "2024-09", "2025-03"])
        self.assertTrue(selected["latest_cpi_reference_month"].eq("2024-02").all())
        self.assertTrue(selected["forecast_cpi_pct"].eq(selected["latest_cpi_pct"]).all())
        self.assertEqual(set(features), {feature.name for feature in FEATURES})


if __name__ == "__main__":
    unittest.main()
