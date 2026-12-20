"""Read and reconcile saved forecast exports for the dashboard."""

from dataclasses import dataclass
import json

import numpy as np
import pandas as pd

from .config import DATA_FOLDER
from .economic_analysis import DATASET_PATH, MEASURES
from .forecast_data import GDP, INFLATION
from .forecast_engine import HORIZONS
from .forecast_intervals import INTERVAL_LEVELS, MIN_CALIBRATION_ERRORS
from .forecast_models import MODEL_NAMES, error_metrics
from .forecast_uncertainty import EXPLORATORY, METHODS


INDICATORS = {"cpi": INFLATION, "gdp": GDP}
MODEL_KEYS = ["horizon_months", "model"]
ORIGIN_KEYS = [*MODEL_KEYS, "origin_date", "target_month"]
INTERVAL_KEYS = [*ORIGIN_KEYS, "method", "nominal_level_pct"]
SUMMARY_KEYS = [*MODEL_KEYS, "method", "nominal_level_pct"]


@dataclass
class ForecastSnapshot:
    points: pd.DataFrame
    history: pd.DataFrame
    backtest: pd.DataFrame
    performance: pd.DataFrame
    latest_intervals: pd.DataFrame
    replay: pd.DataFrame
    uncertainty: pd.DataFrame
    origin: pd.Timestamp
    latest_month: str
    latest_value: float
    latest_release: pd.Timestamp | None
    generated_at: pd.Timestamp | None = None

    def model_at(self, horizon):
        return self.points.loc[self.points["horizon_months"].eq(horizon) &
                               self.points["selected_on_validation"], "model"].item()

    def outlook(self, model, method, level):
        """Attach available bounds without substituting a different calibration."""
        points = self.points if model else self.points.loc[self.points["selected_on_validation"]]
        if model:
            points = points.loc[points["model"].eq(model)]
        intervals = pick_interval(self.latest_intervals, method, level)
        columns = [*ORIGIN_KEYS, "lower_pct", "upper_pct", "calibration_n", "latest_calibration_release"]
        return points.merge(intervals[columns], how="left", on=ORIGIN_KEYS, validate="one_to_one").assign(
            interval_method=method, nominal_level_pct=level
        ).sort_values("horizon_months")


def pick_interval(frame, method, level):
    return frame.loc[frame["method"].eq(method) & frame["nominal_level_pct"].eq(level)]


def forecast_status(folder):
    path = folder / "forecast_status.json"
    if not path.is_file():
        return {"state": "current"}
    status = json.loads(path.read_text(encoding="utf-8"))
    require(status.get("state") in ("current", "older_forecast", "unavailable"),
            "Invalid forecast publication status.")
    return status


def snapshot_paths(indicator, folder=DATA_FOLDER):
    prefix = INDICATORS[indicator].file_prefix
    return {
        "points": folder / f"{prefix}_forecasts.csv",
        "backtest": folder / f"{prefix}_backtest.csv",
        "performance": folder / f"{prefix}_forecast_performance.csv",
        "metadata": folder / f"{prefix}_forecast_metadata.json",
        "history": (folder / "forecast_history.csv" if (folder / "forecast_history.csv").is_file()
                    else folder / DATASET_PATH.name),
        "latest": folder / "uk_forecast_uncertainty_latest.csv",
        "replay": folder / "uk_forecast_uncertainty_replay.csv",
        "comparison": folder / "uk_forecast_uncertainty_comparison.csv",
    }


def load_csv(path, columns, numbers=(), *, indicator=None, optional_numbers=()):
    frame = pd.read_csv(path, usecols=[*columns, *numbers, *optional_numbers])
    if indicator:
        frame = frame.loc[frame["indicator"].eq(indicator)].copy()
    if frame.empty:
        raise ValueError(f"{path.name} has no forecast data for this selection.")
    for name in (*numbers, *optional_numbers):
        values = pd.to_numeric(frame[name], errors="raise")
        if np.isinf(values).any() or (name in numbers and values.isna().any()):
            raise ValueError(f"{path.name} has invalid values in {name}.")
        frame[name] = values
    return frame


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_dates(frame, column, pattern, fmt):
    labels = frame[column]
    require(labels.astype("string").str.fullmatch(pattern).fillna(False).all(), f"Invalid {column}.")
    return pd.to_datetime(labels, format=fmt)


def dates(frame, column):
    return check_dates(frame, column, r"\d{4}-\d{2}-\d{2}", "%Y-%m-%d")


def months(frame, column):
    return check_dates(frame, column, r"\d{4}-\d{2}", "%Y-%m")


def check_keys(frame, columns, label):
    require(not frame[columns].isna().any().any() and not frame.duplicated(columns).any(),
            f"{label} contains missing or duplicate rows.")


def check_targets(frame):
    origins = dates(frame, "origin_date").dt.to_period("M")
    targets = months(frame, "target_month").dt.to_period("M")
    require((targets == origins + frame["horizon_months"].astype(int)).all(),
            "A forecast target month disagrees with its horizon.")


def match_values(rows, parent, keys, columns, label, saved_label="point forecast exports"):
    matched = rows.merge(parent[[*keys, *columns]], how="left", on=keys, validate="many_to_one",
                         suffixes=("", "_saved"))
    for column in columns:
        require(np.allclose(matched[column], matched[f"{column}_saved"], rtol=0, atol=1e-9, equal_nan=True),
                f"{label} disagrees with the {saved_label}.")


def verify_performance(backtest, performance):
    keys = ["phase", *MODEL_KEYS]
    check_keys(performance, keys, "Model performance")
    expected = []
    for (phase, horizon), group in backtest.groupby(["phase", "horizon_months"]):
        baseline = group.loc[group["model"].eq("persistence")]
        paired = set(baseline["origin_date"])
        require(set(group["model"]) == set(MODEL_NAMES) and bool(paired), "Missing backtest model.")
        mae = (baseline["forecast_pct"] - baseline["actual_pct"]).abs().mean()
        for model, rows in group.groupby("model"):
            require(set(rows["origin_date"]) == paired, "Backtest models have different origins.")
            expected.append(dict(phase=phase, horizon_months=horizon, model=model, **error_metrics(
                rows["forecast_pct"], rows["actual_pct"], mae
            )))
    expected = pd.DataFrame(expected)
    require(len(expected) == len(performance), "The model performance groups disagree with the backtest.")
    match_values(performance, expected, keys, [column for column in expected if column not in keys],
                 "The point performance metrics", "backtest")


def verify_fixed_coverage(backtest, performance, replay):
    for level in INTERVAL_LEVELS:
        fixed = pick_interval(replay, "fixed", level)
        bounds = [f"pi{level}_{edge}_pct" for edge in ("lower", "upper")]
        saved = backtest.rename(columns=dict(zip(bounds, ("lower_pct", "upper_pct"))))
        require(len(fixed) == len(saved), "The fixed intervals and final backtest have different samples.")
        match_values(fixed, saved, ORIGIN_KEYS, ["lower_pct", "upper_pct"],
                     "The fixed interval bounds", "final backtest")
        count = f"pi{level}_covered_count"
        coverage = f"pi{level}_coverage_pct"
        expected = fixed.groupby(MODEL_KEYS)["covered"].agg(["sum", "size"]).reset_index()
        expected[count] = expected["sum"]
        expected[coverage] = 100 * expected["sum"] / expected["size"]
        match_values(performance, expected, MODEL_KEYS, [count, coverage],
                     "The fixed interval coverage", "historical interval replay")


def read_snapshot(indicator, paths):
    spec = INDICATORS[indicator]
    value = f"forecast_{spec.field}_pct"
    actual = f"actual_{spec.field}_pct"
    latest_month_col = f"latest_{spec.field}_reference_month"
    latest_value_col = f"latest_{spec.field}_pct"
    flag = "selected_on_validation"
    points = load_csv(paths["points"], [*ORIGIN_KEYS, flag, latest_month_col],
                      [value, latest_value_col]).rename(columns={value: "forecast_pct"})
    check_keys(points, MODEL_KEYS, "Point forecasts")
    require(set(points[MODEL_KEYS].itertuples(index=False, name=None)) ==
            {(horizon, model) for horizon in HORIZONS for model in MODEL_NAMES},
            "The point forecast export is missing a model or horizon.")
    require(points[flag].isin([True, False]).all() and
            points.groupby("horizon_months")[flag].sum().eq(1).all(),
            "The point forecasts must identify one validation selection per horizon.")
    check_targets(points)
    require(points[["origin_date", latest_month_col, latest_value_col]].nunique().eq(1).all(),
            "The point forecasts disagree on the origin or latest observation.")
    origin = dates(points, "origin_date").iloc[0]
    latest_reference = months(points, latest_month_col).iloc[0]
    latest_month = points[latest_month_col].iloc[0]
    latest_value = float(points[latest_value_col].iloc[0])
    require(latest_reference.to_period("M").end_time.normalize() <= origin,
            "The latest observation is later than the forecast origin.")

    metadata = json.loads(paths["metadata"].read_text(encoding="utf-8"))
    require(isinstance(metadata, dict) and metadata.get("origin_date") == origin.date().isoformat(),
            "The forecast metadata and point forecasts have different origins.")
    generated = pd.Timestamp(metadata["generated_at_utc"]) if metadata.get("generated_at_utc") else None
    if generated is not None:
        require(pd.notna(generated) and generated.tzinfo is not None, "The forecast generation time has no timezone.")
    selections = metadata.get("horizon_selections", {})
    require(all(selections.get(str(row.horizon_months), {}).get("selected_model") == row.model
                for row in points.loc[points[flag]].itertuples()),
            "The metadata and point forecasts disagree on model selection.")
    recorded = metadata.get("confirmed_latest_releases", {}).get(spec.source, {})
    release = None
    if recorded.get("reference_month") == latest_month:
        release = pd.Timestamp(recorded["release_date"])
        require(latest_reference <= release <= origin, "The latest release date conflicts with the saved origin.")

    observed = MEASURES[spec.source].column
    history = load_csv(paths["history"], ["reference_month"], optional_numbers=[observed])
    history["date"] = months(history, "reference_month")
    check_keys(history, ["date"], "Observation history")
    history = history.loc[history["date"].le(latest_reference)].sort_values("date").rename(columns={observed: "actual_pct"})
    anchor = history.loc[history["date"].eq(latest_reference), "actual_pct"]
    require(len(anchor) == 1 and np.isclose(anchor.iloc[0], latest_value, rtol=0, atol=1e-9),
            "The observation history disagrees with the saved latest value.")

    backtest_bounds = [f"pi{level}_{edge}_pct" for level in INTERVAL_LEVELS for edge in ("lower", "upper")]
    all_backtest = load_csv(paths["backtest"], [*ORIGIN_KEYS, "phase"], [value, actual],
                            optional_numbers=backtest_bounds).rename(
        columns={value: "forecast_pct", actual: "actual_pct"}).sort_values("target_month")
    check_keys(all_backtest, ["phase", *MODEL_KEYS, "origin_date"], "Backtest")
    check_targets(all_backtest)
    require(all_backtest["phase"].isin(("validation", "final")).all(), "Unknown backtest phase.")
    backtest = all_backtest.loc[all_backtest["phase"].eq("final")]
    require(not backtest.empty and dates(backtest, "origin_date").le(origin).all(),
            "The backtest origin is missing or later than the forecast origin.")
    metrics = ["mae_pp", "rmse_pp", "mean_forecast_error_pp", "n_forecasts"]
    coverage_fields = [f"pi{level}_{field}" for level in INTERVAL_LEVELS for field in ("coverage_pct", "covered_count")]
    performance = load_csv(paths["performance"], [*MODEL_KEYS, "phase", flag], metrics,
                           optional_numbers=["mae_improvement_vs_persistence_pct", *coverage_fields])
    verify_performance(all_backtest, performance)
    performance = performance.loc[performance["phase"].eq("final")].copy()
    require(points.set_index(MODEL_KEYS)[flag].sort_index().equals(
        performance.set_index(MODEL_KEYS)[flag].sort_index()),
        "The model performance file disagrees with the validation choices.")

    latest = read_intervals(paths["latest"], indicator, points)
    replay = read_intervals(paths["replay"], indicator, backtest, historical=True)
    verify_fixed_coverage(backtest, performance, replay)
    uncertainty = load_csv(paths["comparison"], ["indicator", *SUMMARY_KEYS, "economic_period", "analysis_scope"],
                           ["coverage_pct", "average_width_pp", "mean_interval_score_pp", "n_forecasts"],
                           indicator=indicator)
    keys = [*SUMMARY_KEYS, "economic_period"]
    check_keys(uncertainty, keys, "Interval comparison")
    require(uncertainty["analysis_scope"].eq(EXPLORATORY).all() and uncertainty["coverage_pct"].between(0, 100).all()
            and uncertainty["average_width_pp"].ge(0).all(), "The interval comparison has invalid coverage or scope.")
    paired = replay.loc[replay["on_common_origin"]]
    replay_summary = pd.concat([paired, paired.assign(economic_period="all_final")]).groupby(keys).agg(
        n_forecasts=("covered", "size"), coverage_pct=("covered", "mean"),
        average_width_pp=("interval_width_pp", "mean"), mean_interval_score_pp=("interval_score_pp", "mean"),
    ).reset_index()
    replay_summary["coverage_pct"] *= 100
    match_values(uncertainty, replay_summary, keys,
                 ["coverage_pct", "average_width_pp", "mean_interval_score_pp", "n_forecasts"],
                 "The interval comparison", "historical interval replay")
    uncertainty = uncertainty.loc[uncertainty["economic_period"].eq("all_final")].copy()
    require(len(uncertainty) == replay_summary["economic_period"].eq("all_final").sum(),
            "The interval comparison is missing a method or horizon.")
    return ForecastSnapshot(points, history, backtest, performance, latest, replay, uncertainty,
                            origin, latest_month, latest_value, release, generated)


def read_intervals(path, indicator, parent, *, historical=False):
    columns = ["indicator", *INTERVAL_KEYS, "latest_calibration_release"]
    numbers = ["forecast_pct", "lower_pct", "upper_pct", "calibration_n"]
    if historical:
        columns += ["analysis_scope", "economic_period", "on_common_origin", "covered"]
        numbers += ["actual_pct", "interval_width_pp", "interval_score_pp"]
    frame = load_csv(path, columns, numbers, indicator=indicator)
    check_keys(frame, INTERVAL_KEYS, "Saved intervals")
    require(frame["method"].isin(METHODS).all() and frame["nominal_level_pct"].isin(INTERVAL_LEVELS).all()
            and frame["calibration_n"].ge(MIN_CALIBRATION_ERRORS).all()
            and frame["lower_pct"].le(frame["forecast_pct"]).all()
            and frame["upper_pct"].ge(frame["forecast_pct"]).all()
            and dates(frame, "latest_calibration_release").le(dates(frame, "origin_date")).all(),
            "The saved intervals contain inconsistent bounds, calibration dates or methods.")
    if historical:
        require(frame["analysis_scope"].eq(EXPLORATORY).all() and
                frame["on_common_origin"].isin([True, False]).all() and frame["covered"].isin([True, False]).all(),
                "The saved historical intervals are missing their exploratory scope.")
        within = frame["actual_pct"].between(frame["lower_pct"], frame["upper_pct"])
        common = frame.groupby([*ORIGIN_KEYS, "nominal_level_pct"])["method"].transform("nunique").eq(len(METHODS))
        width = frame["upper_pct"] - frame["lower_pct"]
        miss = np.maximum(0, np.maximum(frame["lower_pct"] - frame["actual_pct"],
                                        frame["actual_pct"] - frame["upper_pct"]))
        score = width + 200 * miss / (100 - frame["nominal_level_pct"])
        require(frame["covered"].eq(within).all() and frame["on_common_origin"].eq(common).all()
                and np.allclose(frame["interval_width_pp"], width, rtol=0, atol=1e-9)
                and np.allclose(frame["interval_score_pp"], score, rtol=0, atol=1e-9),
                "The saved interval coverage, widths or scores disagree with their bounds.")
    fields = ["forecast_pct", "actual_pct"] if historical else ["forecast_pct"]
    match_values(frame, parent, ORIGIN_KEYS, fields, "The saved intervals")
    return frame
