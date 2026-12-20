"""Calibrate and check empirical prediction intervals for both forecast targets."""

import numpy as np
import pandas as pd


INTERVAL_LEVELS = (80, 95)
MIN_CALIBRATION_ERRORS = 20
GROUP_KEYS = ["horizon_months", "model"]


def empirical_half_width(absolute_errors, level):
    """Use the higher observed order statistic at the requested percentile."""
    return float(np.quantile(absolute_errors, level / 100, method="higher"))


def calibrate_intervals(backtest):
    """Use only pre-final, walk-forward errors from the chosen model specification."""
    validation = backtest.loc[backtest["phase"].eq("validation")]
    widths = []
    for (horizon, model), rows in validation.groupby(GROUP_KEYS, sort=False):
        errors = rows["error_pp"].dropna().abs().to_numpy()
        if len(errors) < MIN_CALIBRATION_ERRORS or not np.isfinite(errors).all():
            raise ValueError(f"Insufficient finite calibration errors for {model} at {horizon} months.")
        widths.append({
            "horizon_months": horizon,
            "model": model,
            "interval_calibration_n": len(errors),
            **{
                f"pi{level}_half_width_pp": empirical_half_width(errors, level)
                for level in INTERVAL_LEVELS
            },
        })
    if not widths:
        raise ValueError("Prediction intervals require validation forecasts.")
    return pd.DataFrame(widths)


def add_bounds(rows, forecast_col):
    """Apply fixed half-widths around each point forecast."""
    for level in INTERVAL_LEVELS:
        half_width = rows[f"pi{level}_half_width_pp"]
        rows[f"pi{level}_lower_pct"] = rows[forecast_col] - half_width
        rows[f"pi{level}_upper_pct"] = rows[forecast_col] + half_width
    return rows


def add_forecast_intervals(forecasts, backtest, performance, field):
    """Add bounds to current and final forecasts, then count final-period coverage."""
    forecast_col = f"forecast_{field}_pct"
    actual_col = f"actual_{field}_pct"
    widths = calibrate_intervals(backtest)
    forecasts = add_bounds(forecasts.merge(widths, on=GROUP_KEYS, how="left", validate="many_to_one"), forecast_col)
    # Attaching the widths to final rows only keeps the calibration sample separate from reported coverage.
    keys = ["phase", *GROUP_KEYS]
    final_widths = widths.assign(phase="final")
    backtest = add_bounds(backtest.merge(final_widths, on=keys, how="left", validate="many_to_one"), forecast_col)
    final = backtest["phase"].eq("final")
    if forecasts["interval_calibration_n"].isna().any() or backtest.loc[final, "interval_calibration_n"].isna().any():
        raise ValueError("Missing interval calibration for a forecast model or horizon.")

    covered_columns = []
    for level in INTERVAL_LEVELS:
        col = f"pi{level}_covered"
        covered = backtest[actual_col].between(backtest[f"pi{level}_lower_pct"], backtest[f"pi{level}_upper_pct"])
        backtest[col] = covered.astype("boolean").where(final)
        covered_columns.append(col)

    counts = backtest.loc[final].groupby(keys, sort=False)[covered_columns].sum().add_suffix("_count")
    performance = performance.merge(final_widths, on=keys, how="left", validate="one_to_one")
    performance = performance.merge(counts.reset_index(), on=keys, how="left", validate="one_to_one")
    for level in INTERVAL_LEVELS:
        covered_count = performance[f"pi{level}_covered_count"]
        performance[f"pi{level}_coverage_pct"] = 100 * covered_count / performance["n_forecasts"]
    return forecasts, backtest, performance, widths
