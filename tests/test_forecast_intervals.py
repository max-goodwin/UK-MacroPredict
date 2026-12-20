"""Check interval calibration, nesting, and final-period coverage."""

import unittest

import pandas as pd

from src.forecast_intervals import add_forecast_intervals, calibrate_intervals


def examples():
    points, backtest, performance = [], [], []
    for horizon, model, scale in [(1, "persistence", 1), (1, "ridge", 2), (3, "ridge", 3)]:
        group = {"horizon_months": horizon, "model": model}
        points.append({**group, "forecast_cpi_pct": 2.0})
        for phase, errors in [("validation", range(1, 21)), ("final", (16, 18, -20, 25))]:
            for error in errors:
                backtest.append({
                    **group, "phase": phase, "forecast_cpi_pct": 2.0,
                    "actual_cpi_pct": 2.0 - error * scale, "error_pp": error * scale,
                })
            performance.append({**group, "phase": phase, "n_forecasts": len(errors)})
    return pd.DataFrame(points), pd.DataFrame(backtest), pd.DataFrame(performance)


class IntervalTests(unittest.TestCase):
    def test_interval_quantiles_are_absolute_and_model_and_horizon_specific(self):
        _, backtest, _ = examples()
        backtest["error_pp"] *= -1
        calibration = calibrate_intervals(backtest)
        self.assertEqual(list(calibration["interval_calibration_n"]), [20, 20, 20])
        self.assertEqual(list(calibration["pi80_half_width_pp"]), [17, 34, 51])
        self.assertEqual(list(calibration["pi95_half_width_pp"]), [20, 40, 60])

    def test_final_errors_cannot_change_current_or_historical_interval_bounds(self):
        points, backtest, performance = examples()
        original = add_forecast_intervals(points, backtest, performance, "cpi")
        backtest.loc[backtest["phase"].eq("final"), ["error_pp", "actual_cpi_pct"]] = 10000
        shifted = add_forecast_intervals(points, backtest, performance, "cpi")
        pd.testing.assert_frame_equal(original[0], shifted[0])
        pd.testing.assert_frame_equal(original[3], shifted[3])
        pd.testing.assert_frame_equal(original[1].filter(regex="_(lower|upper)_"), shifted[1].filter(regex="_(lower|upper)_"))
        self.assertTrue(shifted[2].loc[shifted[2]["phase"].eq("final"), "pi95_coverage_pct"].eq(0).all())

    def test_nested_bounds_and_final_coverage_include_endpoints(self):
        points, backtest, performance = examples()
        forecast, history, scores, _ = add_forecast_intervals(points, backtest, performance, "cpi")
        self.assertTrue((forecast["pi95_lower_pct"] <= forecast["pi80_lower_pct"]).all())
        self.assertTrue((forecast["pi95_upper_pct"] >= forecast["pi80_upper_pct"]).all())
        validation = history["phase"].eq("validation")
        self.assertTrue(history.loc[validation, "pi80_lower_pct"].isna().all())
        self.assertTrue(history.loc[validation, "pi95_covered"].isna().all())
        final = scores[scores["phase"].eq("final")]
        # 16 is inside both bands, 18 is inside the 95% band, -20 is on its upper edge.
        self.assertTrue(final["pi80_covered_count"].eq(1).all())
        self.assertTrue(final["pi95_covered_count"].eq(3).all())
        self.assertTrue(final["pi80_coverage_pct"].eq(25).all())
        self.assertTrue(final["pi95_coverage_pct"].eq(75).all())

    def test_missing_or_insufficient_calibration_is_reported(self):
        _, backtest, _ = examples()
        with self.assertRaisesRegex(ValueError, "require validation"):
            calibrate_intervals(backtest[backtest["phase"].eq("final")])
        with self.assertRaisesRegex(ValueError, "Insufficient"):
            calibrate_intervals(backtest.iloc[1:])


if __name__ == "__main__":
    unittest.main()
