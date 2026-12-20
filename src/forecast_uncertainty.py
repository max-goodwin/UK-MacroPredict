"""Replay alternative interval calibrations from saved CPI and GDP forecasts."""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .config import DATA_FOLDER, REPORT_FOLDER
from .forecast_data import GDP, INFLATION
from .forecast_intervals import INTERVAL_LEVELS, MIN_CALIBRATION_ERRORS, empirical_half_width


# Fixed in advance. Three years responds sooner; five years retains more tail observations.
METHODS = {"fixed": None, "expanding": None, "rolling_36m": 36, "rolling_60m": 60}
METHOD_LABELS = {
    "fixed": "Fixed (original)",
    "expanding": "Expanding",
    "rolling_36m": "Rolling 36 months",
    "rolling_60m": "Rolling 60 months",
}
EXPLORATORY = "exploratory_replay_of_previous_final_period"
FORECAST_SERIES = {"cpi": INFLATION, "gdp": GDP}
GROUP_KEYS = ["indicator", "model", "horizon_months", "selected_on_validation"]


@dataclass
class Calibration:
    errors: np.ndarray
    first_release: pd.Timestamp
    last_release: pd.Timestamp

    @property
    def count(self):
        return len(self.errors)


def calendar_period(target_month):
    """Classify by outcome reference month, independently of forecast origin or release."""
    month = pd.Period(target_month, freq="M")
    if month < pd.Period("2020-03", freq="M"):
        return "pre_pandemic"
    if month < pd.Period("2022-01", freq="M"):
        return "pandemic"
    return "post_pandemic"


def read_exports(indicator, spec, folder=DATA_FOLDER):
    """Read the existing immutable-in-this-workflow point and backtest exports."""
    backtest = pd.read_csv(folder / f"{spec.file_prefix}_backtest.csv")
    latest = pd.read_csv(folder / f"{spec.file_prefix}_forecasts.csv")
    names = {f"forecast_{spec.field}_pct": "forecast_pct", f"actual_{spec.field}_pct": "actual_pct"}
    backtest = backtest.rename(columns=names).assign(indicator=indicator)
    latest = latest.rename(columns=names).assign(indicator=indicator)
    for frame in (backtest, latest):
        frame["origin_date"] = pd.to_datetime(frame["origin_date"], format="%Y-%m-%d")
        targets = pd.PeriodIndex(frame["target_month"], freq="M")
        expected = pd.PeriodIndex(frame["origin_date"], freq="M") + frame["horizon_months"].to_numpy()
        if not (targets == expected).all() or frame.duplicated(["model", "horizon_months", "origin_date"]).any():
            raise ValueError(f"{indicator}: invalid target alignment or duplicate forecast origins.")
        if not np.isfinite(frame["forecast_pct"].to_numpy()).all():
            raise ValueError(f"{indicator}: non-finite point forecasts.")

    backtest["target_available_on"] = pd.to_datetime(backtest["target_available_on"], format="%Y-%m-%d")
    target_ends = pd.PeriodIndex(backtest["target_month"], freq="M").to_timestamp(how="end").normalize()
    if (backtest["target_available_on"].isna().any()
            or (backtest["target_available_on"] < target_ends).any()):
        raise ValueError(f"{indicator}: a saved target has a missing or invalid release date.")
    actuals = backtest["actual_pct"]
    if (not np.isfinite(actuals.to_numpy()).all()
            or not np.allclose(backtest["error_pp"], backtest["forecast_pct"] - actuals, rtol=0, atol=1e-10)):
        raise ValueError(f"{indicator}: saved errors disagree with point forecasts and actuals.")
    if not set(backtest["phase"]).issubset({"validation", "final"}):
        raise ValueError(f"{indicator}: unknown backtest phase.")
    return backtest.assign(economic_period=backtest["target_month"].map(calendar_period)), latest


def calibration_samples(history, origin):
    """Release-date filter for one indicator, model and horizon at one UK cutoff."""
    known = history.loc[history["origin_date"].lt(origin) & history["target_available_on"].le(origin)]
    samples = {}
    for method, window in METHODS.items():
        if method == "fixed":
            rows = known.loc[known["phase"].eq("validation")]
        elif window is None:
            rows = known
        else:
            first_day = (origin.to_period("M") - (window - 1)).start_time
            rows = known.loc[known["target_available_on"].ge(first_day)]
        releases = rows["target_available_on"]
        samples[method] = Calibration(rows["error_pp"].abs().to_numpy(), releases.min(), releases.max())
    return samples


def interval_score(actual, lower, upper, level):
    """Width plus the Winkler penalty for a miss, in percentage points (lower is better)."""
    if not 0 < level < 100 or lower > upper:
        raise ValueError("Interval bounds or nominal level are invalid.")
    alpha = (100 - level) / 100
    miss_distance = max(lower - actual, actual - upper, 0)
    return (upper - lower) + 2 / alpha * miss_distance


def intervals_at(row, history):
    """Calculate four interval variants around the same immutable point forecast."""
    samples = calibration_samples(history, row["origin_date"])
    fixed = samples["fixed"]
    if row["interval_calibration_n"] != fixed.count:
        raise ValueError("The saved fixed interval used validation errors unavailable at this origin.")
    for method, sample in samples.items():
        if sample.count < MIN_CALIBRATION_ERRORS:
            continue
        for level in INTERVAL_LEVELS:
            if method == "fixed":
                lo = row[f"pi{level}_lower_pct"]
                hi = row[f"pi{level}_upper_pct"]
                half_width = row[f"pi{level}_half_width_pp"]
                expected = empirical_half_width(sample.errors, level)
                expected_bounds = (row["forecast_pct"] - expected, row["forecast_pct"] + expected)
                if not np.allclose((half_width, lo, hi), (expected, *expected_bounds), rtol=0, atol=1e-10):
                    raise ValueError("The saved fixed interval disagrees with the eligible validation errors.")
            else:
                half_width = empirical_half_width(sample.errors, level)
                lo = row["forecast_pct"] - half_width
                hi = row["forecast_pct"] + half_width
            yield {
                "method": method,
                "nominal_level_pct": level,
                "origin_date": row["origin_date"],
                "target_month": row["target_month"],
                "forecast_pct": row["forecast_pct"],
                "calibration_n": sample.count,
                "earliest_calibration_release": sample.first_release,
                "latest_calibration_release": sample.last_release,
                "half_width_pp": half_width,
                "lower_pct": lo,
                "upper_pct": hi,
                "interval_width_pp": hi - lo,
            }


def replay_intervals(backtest, latest):
    """Create additive exports for final-period replay and the saved current origins."""
    replayed, current = [], []
    latest_groups = latest.groupby(GROUP_KEYS, sort=False)
    for keys, history in backtest.groupby(GROUP_KEYS, sort=False):
        group = dict(zip(GROUP_KEYS, keys))
        final = history.loc[history["phase"].eq("final")]
        for _, row in final.iterrows():
            for interval in intervals_at(row, history):
                actual = row["actual_pct"]
                lower, upper = interval["lower_pct"], interval["upper_pct"]
                replayed.append({
                    **group, **interval,
                    "analysis_scope": EXPLORATORY,
                    "economic_period": row["economic_period"],
                    "target_available_on": row["target_available_on"],
                    "actual_pct": actual,
                    "error_pp": row["error_pp"],
                    "covered": lower <= actual <= upper,
                    "interval_score_pp": interval_score(actual, lower, upper, interval["nominal_level_pct"]),
                })
        for _, row in latest_groups.get_group(keys).iterrows():
            current.extend({**group, **interval} for interval in intervals_at(row, history))
    replay = pd.DataFrame(replayed)
    if replay.empty:
        raise ValueError("No archived final forecasts are eligible for interval replay.")
    origin_group = [*GROUP_KEYS, "nominal_level_pct", "origin_date"]
    replay["on_common_origin"] = replay.groupby(origin_group)["method"].transform("nunique").eq(len(METHODS))
    return replay, pd.DataFrame(current)


def summarize_intervals(replay):
    """Compare methods only at origins where all four were eligible."""
    paired = replay.loc[replay["on_common_origin"]]
    groups = ["analysis_scope", *GROUP_KEYS, "nominal_level_pct", "method", "economic_period"]
    all_periods = paired.assign(economic_period="all_final")
    summary = pd.concat([all_periods, paired], ignore_index=True).groupby(groups, sort=False).agg(
        n_forecasts=("covered", "size"),
        n_covered=("covered", "sum"),
        average_width_pp=("interval_width_pp", "mean"),
        mean_interval_score_pp=("interval_score_pp", "mean"),
    ).reset_index()
    summary["coverage_pct"] = 100 * summary["n_covered"] / summary["n_forecasts"]
    return summary


def summarize_errors(backtest):
    """Describe point forecast errors by the outcome's economic period and the saved phase."""
    groups = [*GROUP_KEYS, "economic_period", "phase"]
    results = backtest.assign(
        absolute_error_pp=backtest["error_pp"].abs(),
        squared_error_pp=backtest["error_pp"].pow(2),
    ).groupby(groups, sort=False).agg(
        n_forecasts=("error_pp", "size"),
        first_target_month=("target_month", "min"),
        last_target_month=("target_month", "max"),
        mean_error_pp=("error_pp", "mean"),
        mae_pp=("absolute_error_pp", "mean"),
        median_absolute_error_pp=("absolute_error_pp", "median"),
        p95_absolute_error_pp=("absolute_error_pp", lambda values: empirical_half_width(values, 95)),
        mean_squared_error=("squared_error_pp", "mean"),
    ).reset_index()
    results["rmse_pp"] = np.sqrt(results.pop("mean_squared_error"))
    results["analysis_scope"] = np.where(
        results["phase"].eq("final"), EXPLORATORY, "descriptive_original_validation_errors"
    )
    return results


def main(*, archive=True):
    from .uncertainty_charts import save_comparison_chart

    replays, current, diagnostics = [], [], []
    for indicator, spec in FORECAST_SERIES.items():
        backtest, latest = read_exports(indicator, spec)
        replay, intervals = replay_intervals(backtest, latest)
        replays.append(replay)
        current.append(intervals)
        diagnostics.append(summarize_errors(backtest))

    replay = pd.concat(replays, ignore_index=True)
    summary = summarize_intervals(replay)
    replay.to_csv(DATA_FOLDER / "uk_forecast_uncertainty_replay.csv", index=False)
    summary.to_csv(DATA_FOLDER / "uk_forecast_uncertainty_comparison.csv", index=False)
    latest_intervals = pd.concat(current, ignore_index=True)
    latest_intervals.to_csv(DATA_FOLDER / "uk_forecast_uncertainty_latest.csv", index=False)
    pd.concat(diagnostics, ignore_index=True).to_csv(DATA_FOLDER / "uk_forecast_error_periods.csv", index=False)
    for indicator, spec in FORECAST_SERIES.items():
        selected = summary.loc[summary["indicator"].eq(indicator) & summary["selected_on_validation"]
                               & summary["economic_period"].eq("all_final")]
        path = REPORT_FOLDER / f"{spec.file_prefix}_uncertainty_comparison.png"
        save_comparison_chart(selected, spec.title, path, METHOD_LABELS)
    from .archive_workflow import capture_exports

    if archive:
        for indicator in FORECAST_SERIES:
            capture_exports(indicator, adaptive=latest_intervals)
    print("Wrote uncertainty comparisons from the previously evaluated final period (exploratory).")
    print(f"{len(replay):,} replayed interval rows across both indicators.")


if __name__ == "__main__":
    main()
