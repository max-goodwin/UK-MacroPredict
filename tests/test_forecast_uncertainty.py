"""Verify time-causal calibration, interval scores and fair comparisons."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import pandas as pd

from src.forecast_data import INFLATION
from src.forecast_intervals import empirical_half_width
from src.forecast_uncertainty import (
    METHODS,
    calendar_period,
    calibration_samples,
    interval_score,
    intervals_at,
    read_exports,
    replay_intervals,
    summarize_errors,
    summarize_intervals,
)


def archive(horizon=1, model="autoregression", error_scale=1):
    origins = pd.date_range("2017-01-31", "2019-09-30", freq="ME")
    dates = origins.to_period("M") + horizon
    errors = np.arange(1, len(origins) + 1) / 10 * error_scale
    base = {
        "horizon_months": horizon, "indicator": "cpi", "model": model,
        "selected_on_validation": model == "autoregression", "forecast_pct": 2.0,
    }
    validation = pd.DataFrame({
        **base, "origin_date": origins, "target_month": dates.astype(str),
        "target_available_on": (dates + 1).to_timestamp(how="end").normalize(),
        "phase": "validation", "error_pp": errors, "actual_pct": 2 - errors,
        "economic_period": "pre_pandemic",
    })
    widths = {"interval_calibration_n": len(validation)}
    for level in (80, 95):
        width = empirical_half_width(errors, level)
        widths.update({
            f"pi{level}_half_width_pp": width,
            f"pi{level}_lower_pct": 2 - width,
            f"pi{level}_upper_pct": 2 + width,
        })
    forecast_origin = pd.Timestamp("2020-02-29")
    target_month = forecast_origin.to_period("M") + horizon
    replay = {
        **base, **widths, "origin_date": forecast_origin, "target_month": str(target_month),
        "target_available_on": (target_month + 1).end_time.normalize(),
        "phase": "final", "error_pp": 2.0, "actual_pct": 0.0, "economic_period": "pandemic",
    }
    current = pd.DataFrame([{
        **base, **widths, "origin_date": pd.Timestamp("2020-05-31"),
        "target_month": str(pd.Period("2020-05", freq="M") + horizon),
    }])
    return pd.concat([validation, pd.DataFrame([replay])], ignore_index=True), current


class AdaptiveCalibrationTests(unittest.TestCase):
    def test_exact_release_day_is_eligible_and_unreleased_overlapping_error_is_excluded(self):
        cutoff = pd.Timestamp("2024-06-30")
        history = pd.DataFrame({
            # The March origin precedes a number of eligible rows, but its outcome is still unknown.
            "origin_date": pd.to_datetime(["2024-01-31", "2024-02-29", "2024-03-31", "2024-06-30"]),
            "target_available_on": pd.to_datetime(["2024-05-31", "2024-06-30", "2024-07-01", "2024-06-30"]),
            "phase": ["final"] * 4, "error_pp": [1, -2, 999, 1000],
        })
        samples = calibration_samples(history, cutoff)
        self.assertEqual(samples["expanding"].errors.tolist(), [1, 2])
        self.assertEqual(samples["rolling_36m"].last_release, cutoff)
        self.assertEqual(samples["fixed"].count, 0)

    def test_rolling_windows_use_release_calendar_months(self):
        cutoff = pd.Timestamp("2025-01-15")
        history = pd.DataFrame({
            "origin_date": pd.to_datetime(["2019-09-30", "2019-10-31", "2021-09-30", "2021-10-31", "2024-10-31"]),
            "target_available_on": pd.to_datetime(["2020-01-31", "2020-02-01", "2022-01-31", "2022-02-01", "2025-01-14"]),
            "phase": ["final"] * 5, "error_pp": [1, 2, 3, 4, 5],
        })
        samples = calibration_samples(history, cutoff)
        self.assertEqual(samples["rolling_36m"].errors.tolist(), [4, 5])
        self.assertEqual(samples["rolling_60m"].errors.tolist(), [2, 3, 4, 5])
        self.assertEqual(samples["expanding"].count, 5)

    def test_future_errors_never_change_an_earlier_interval(self):
        history, _ = archive()
        current = history.iloc[-1]
        original = list(intervals_at(current, history))
        altered = history.copy()
        altered.loc[altered["target_available_on"].gt(current["origin_date"]), "error_pp"] = 1000
        self.assertEqual(original, list(intervals_at(current, altered)))

    def test_stored_fixed_interval_is_reused_and_expanding_learns_after_release(self):
        history, current = archive()
        replay, latest = replay_intervals(history, current)
        saved = history.iloc[-1]
        fixed = replay.query("method == 'fixed' and nominal_level_pct == 80").iloc[0]
        self.assertEqual(fixed["lower_pct"], saved["pi80_lower_pct"])
        self.assertEqual(fixed["upper_pct"], saved["pi80_upper_pct"])
        expanding = latest.query("method == 'expanding' and nominal_level_pct == 80").iloc[0]
        self.assertEqual(expanding["calibration_n"], saved["interval_calibration_n"] + 1)
        self.assertTrue((replay["latest_calibration_release"] <= replay["origin_date"]).all())

    def test_other_models_and_horizons_do_not_enter_calibration(self):
        first, first_current = archive()
        other_model, other_current = archive(model="ridge", error_scale=10)
        other_horizon, horizon_current = archive(horizon=3, error_scale=20)
        all_results, _ = replay_intervals(
            pd.concat([first, other_model, other_horizon]), pd.concat([first_current, other_current, horizon_current])
        )
        first_only, _ = replay_intervals(first, first_current)
        same_group = all_results.query("model == 'autoregression' and horizon_months == 1").reset_index(drop=True)
        pd.testing.assert_frame_equal(same_group, first_only)

    def test_no_fallback_to_wider_window_when_short_rolling_sample_is_insufficient(self):
        history, current = archive()
        current["origin_date"] = pd.Timestamp("2023-03-31")
        current["target_month"] = "2023-04"
        _, latest = replay_intervals(history, current)
        self.assertEqual(set(latest["method"]), {"fixed", "expanding", "rolling_60m"})


class IntervalComparisonTests(unittest.TestCase):
    def test_winkler_inside_on_bound_and_outside_at_both_levels(self):
        self.assertEqual(interval_score(2, 1, 3, 80), 2)
        self.assertEqual(interval_score(3, 1, 3, 95), 2)
        self.assertEqual(interval_score(0, 1, 3, 80), 12)
        self.assertEqual(interval_score(4, 1, 3, 95), 42)
        with self.assertRaises(ValueError):
            interval_score(0, 3, 1, 80)

    def test_summary_uses_only_common_origins_and_keeps_levels_separate(self):
        history, latest = archive()
        replay, _ = replay_intervals(history, latest)
        incomplete = replay[replay["method"].ne("rolling_36m")].assign(
            on_common_origin=False, interval_width_pp=10000, interval_score_pp=10000
        )
        summary = summarize_intervals(pd.concat([replay, incomplete]))
        self.assertEqual(set(summary["method"]), set(METHODS))
        self.assertEqual(set(summary["nominal_level_pct"]), {80, 95})
        self.assertTrue(summary["n_forecasts"].eq(1).all())
        self.assertTrue(summary["mean_interval_score_pp"].lt(10000).all())

    def test_period_boundaries_use_target_month_and_summary_preserves_original_phase(self):
        self.assertEqual(calendar_period("2020-02"), "pre_pandemic")
        self.assertEqual(calendar_period("2020-03"), "pandemic")
        self.assertEqual(calendar_period("2021-12"), "pandemic")
        self.assertEqual(calendar_period("2022-01"), "post_pandemic")
        history, _ = archive()
        summary = summarize_errors(history)
        self.assertEqual(set(zip(summary["phase"], summary["economic_period"])),
                         {("validation", "pre_pandemic"), ("final", "pandemic")})
        self.assertTrue(summary.loc[summary["phase"].eq("final"), "mae_pp"].eq(2).all())

    def test_reader_rejects_an_impossible_release(self):
        history, latest = archive()
        history.loc[0, "target_available_on"] = pd.Timestamp("2017-01-01")
        names = {"forecast_pct": "forecast_cpi_pct", "actual_pct": "actual_cpi_pct"}
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            history.rename(columns=names).to_csv(folder / "uk_inflation_backtest.csv", index=False)
            latest.rename(columns=names).to_csv(folder / "uk_inflation_forecasts.csv", index=False)
            with self.assertRaisesRegex(ValueError, "release date"):
                read_exports("cpi", INFLATION, folder)


if __name__ == "__main__":
    unittest.main()
