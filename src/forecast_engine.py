"""Shared chronological forecast evaluation and export command."""

import argparse
from dataclasses import asdict
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from zoneinfo import ZoneInfo

import pandas as pd

from .archive_workflow import MODEL_VERSION, capture_exports
from .config import DATA_FOLDER, REPORT_FOLDER
from .economic_analysis import DATASET_PATH, MEASURES, METADATA_PATH
from .forecast_data import RELEASE_DELAYS, ForecastData, month_ends, read_inputs
from .forecast_intervals import INTERVAL_LEVELS, MIN_CALIBRATION_ERRORS, add_forecast_intervals
from .forecast_models import MODEL_LABELS, MODEL_NAMES, MIN_TRAINING_ROWS, error_metrics, predict_models


HORIZONS = (1, 3, 6, 12)
VALIDATION_START = pd.Timestamp("2015-01-01")
EVALUATION_START = pd.Timestamp("2020-01-01")
VALIDATION_CUTOFF = EVALUATION_START - pd.Timedelta(days=1)
RIDGE_ALPHAS = (0.1, 1.0, 10.0, 100.0)
FORECAST_VERSIONS = {
    "model": MODEL_VERSION, "features": 1, "release_policy": 1, "evaluation": 1,
    "calibration": 1, "export_schema": 1,
}


def walk_forward(data, historical_features, horizon, start, score_cutoff, alphas):
    """Refit at each month-end and retain origins shared by all four models."""
    rows = []
    for origin, current in historical_features.loc[start:score_cutoff].iterrows():
        target = origin.to_period("M") + horizon
        release = data.target_releases.get(target, pd.NaT)
        if pd.isna(release) or release > score_cutoff:
            continue
        training = data.supervised_rows(historical_features, horizon, origin)
        forecasts, ridge = predict_models(data.known_targets(origin), training, current, alphas, data.spec)
        if not forecasts or any(fit is None for fit in (*forecasts.values(), *ridge.values())):
            continue

        actual = float(data.target.loc[target])
        candidates = [(name, None, fit) for name, fit in forecasts.items()]
        candidates.extend(("ridge", alpha, fit) for alpha, fit in ridge.items())
        for name, alpha, fit in candidates:
            rows.append({
                "horizon_months": horizon,
                "origin_date": origin.date().isoformat(),
                "target_month": str(target),
                "target_available_on": release.date().isoformat(),
                "model": name,
                "ridge_alpha": alpha,
                f"actual_{data.spec.field}_pct": actual,
                f"forecast_{data.spec.field}_pct": fit.value,
                "error_pp": fit.value - actual,
                "training_observations": fit.training_observations,
            })
    if not rows:
        raise ValueError(f"No common backtest origins for the {horizon}-month horizon from {start.date()}.")
    return pd.DataFrame(rows)


def model_mae(rows):
    """Return mean absolute errors by model on the shared origins."""
    return rows["error_pp"].abs().groupby(rows["model"]).mean()


def evaluate(data, historical_features, as_of):
    """Tune and nominate on validation, then score the frozen choices after the split."""
    backtests = []
    performance = []
    selections = {}
    for horizon in HORIZONS:
        validation = walk_forward(
            data, historical_features, horizon, VALIDATION_START, min(as_of, VALIDATION_CUTOFF), RIDGE_ALPHAS
        )
        ridge_rows = validation[validation["model"] == "ridge"]
        alpha_mae = ridge_rows["error_pp"].abs().groupby(ridge_rows["ridge_alpha"]).mean()
        alpha = float(alpha_mae.idxmin())
        validation = validation[validation["ridge_alpha"].isna() | validation["ridge_alpha"].eq(alpha)]
        validation_mae = model_mae(validation)
        selected = min(MODEL_NAMES, key=validation_mae.__getitem__)
        selections[horizon] = {
            "selected_model": selected,
            "ridge_alpha": alpha,
            "ridge_candidate_validation_mae_pp": {str(a): float(mae) for a, mae in alpha_mae.items()},
        }
        final = walk_forward(
            data, historical_features, horizon, EVALUATION_START, as_of, (alpha,)
        )
        for phase, results in (("validation", validation), ("final", final)):
            results = results.assign(phase=phase, selected_on_validation=results["model"].eq(selected))
            backtests.append(results)
            persistence_errors = results.loc[results["model"].eq("persistence"), "error_pp"]
            persistence_mae = float(persistence_errors.abs().mean())
            for model, rows in results.groupby("model", sort=False):
                performance.append({
                    "phase": phase,
                    "horizon_months": horizon,
                    "model": model,
                    "selected_on_validation": model == selected,
                    "ridge_alpha": alpha if model == "ridge" else None,
                    "first_origin_date": rows["origin_date"].iloc[0],
                    "last_origin_date": rows["origin_date"].iloc[-1],
                    **error_metrics(
                        rows[f"forecast_{data.spec.field}_pct"], rows[f"actual_{data.spec.field}_pct"],
                        persistence_mae,
                    ),
                })
    return pd.concat(backtests, ignore_index=True), pd.DataFrame(performance), selections


def latest_forecasts(data, historical_features, as_of, selections):
    """Fit each direct horizon and return predictions as of the requested UK date."""
    current = data.features_at([as_of]).iloc[0]
    known_targets = data.known_targets(as_of)
    missing = current.index[current.isna()].tolist()
    if missing:
        raise ValueError(f"Required forecast inputs unavailable by {as_of.date()}: {', '.join(missing)}.")
    origin_month = as_of.to_period("M")
    rows, fitted = [], {}
    for horizon, choice in selections.items():
        training = data.supervised_rows(historical_features, horizon, as_of)
        alpha = choice["ridge_alpha"]
        forecasts, ridge = predict_models(known_targets, training, current, (alpha,), data.spec)
        if not forecasts or any(fit is None for fit in (*forecasts.values(), *ridge.values())):
            raise ValueError(f"Insufficient training observations for the {horizon}-month forecast.")
        forecasts["ridge"] = ridge[alpha]
        fitted[horizon] = {model: asdict(fit) for model, fit in forecasts.items()}
        for model, fit in forecasts.items():
            rows.append({
                "origin_date": as_of.date().isoformat(),
                "horizon_months": horizon,
                "target_month": str(origin_month + horizon),
                "model": model,
                "selected_on_validation": model == choice["selected_model"],
                "ridge_alpha": alpha if model == "ridge" else None,
                f"forecast_{data.spec.field}_pct": fit.value,
                "training_observations": fit.training_observations,
                f"latest_{data.spec.field}_reference_month": str(known_targets.index[-1]),
                f"latest_{data.spec.field}_pct": float(known_targets.iloc[-1]),
            })
    used_features = {}
    for feature in data.spec.features:
        reference = origin_month - feature.lag
        measure = MEASURES[feature.source]
        used_features[feature.name] = {
            "source": feature.source,
            "column": measure.column,
            "transformation": measure.transformation,
            "unit": measure.unit,
            "lag_months": feature.lag,
            "reference_month": str(reference),
            "available_on": data.available_on.loc[reference, feature.source].date().isoformat(),
            "value": float(current[feature.name]),
        }
    return pd.DataFrame(rows), fitted, used_features


def save_chart(backtest, spec, series_id, path):
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt

    final = backtest[backtest["phase"] == "final"]
    first = final["target_month"].min()
    last = final["target_month"].max()
    fig, axes = plt.subplots(2, 2, figsize=(12, 7.4), sharey=True)
    fig.subplots_adjust(left=0.085, right=0.977, top=0.845, bottom=0.145, hspace=0.42, wspace=0.19)
    fig.text(0.085, 0.95, spec.title, fontsize=20, fontweight="bold", color="#152438")
    fig.text(0.085, 0.905, "Final-period forecasts and actuals by target month",
             fontsize=11, color="#465568")
    for ax, horizon in zip(axes.flat, HORIZONS):
        panel = final[final["horizon_months"] == horizon]
        selected = panel[panel["selected_on_validation"]]
        months = pd.PeriodIndex(selected["target_month"], freq="M").to_timestamp()
        model = selected["model"].iloc[0]
        ax.fill_between(months, selected["pi95_lower_pct"], selected["pi95_upper_pct"],
                        color="#2464a0", alpha=0.09, linewidth=0)
        ax.fill_between(months, selected["pi80_lower_pct"], selected["pi80_upper_pct"],
                        color="#2464a0", alpha=0.16, linewidth=0)
        ax.plot(months, selected[f"actual_{spec.field}_pct"], color="#152438", linewidth=1.9,
                label=spec.observed_label)
        ax.plot(months, selected[f"forecast_{spec.field}_pct"], color="#2464a0", linewidth=1.6,
                label=MODEL_LABELS[model])
        if model != "persistence":
            baseline = panel[panel["model"] == "persistence"]
            ax.plot(months, baseline[f"forecast_{spec.field}_pct"], color="#737e8b", linewidth=1.0,
                    linestyle="--", label="Persistence")
        ax.set_title(f"{horizon}-month horizon", loc="left", fontsize=11, fontweight="bold")
        ax.set_xlim(pd.Timestamp(first).replace(month=1, day=1), pd.Timestamp(last))
        ax.xaxis.set_major_locator(mdates.YearLocator(2))
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
        ax.spines[["top", "right"]].set_visible(False)
        ax.spines[["left", "bottom"]].set_color("#c9d1db")
        ax.tick_params(axis="both", colors="#465568", length=0, labelsize=9)
        ax.grid(axis="y", color="#e5e9ef", linewidth=0.65)
        ax.legend(loc="upper right", frameon=False, fontsize=8)
    fig.supylabel(spec.chart_unit, x=0.027, fontsize=10, color="#465568")
    fig.text(0.085, 0.090, "Shading marks the validation-selected model’s 80% (inner) and 95% (outer) intervals.",
             fontsize=9, color="#465568")
    fig.text(0.085, 0.063, "Retrospective walk-forward backtest using revised data and assumed publication delays.",
             fontsize=9, color="#465568")
    fig.text(0.085, 0.035, f"Source  ONS {series_id} and UK MacroPredict analysis",
             fontsize=9, color="#465568")
    fig.savefig(path, dpi=170, facecolor="white")
    plt.close(fig)


def run(as_of, spec, *, archive=True, forward_eligible=True):
    input_hashes = {path.name: sha256(path.read_bytes()).hexdigest() for path in (DATASET_PATH, METADATA_PATH)}
    observations, sources = read_inputs()
    data = ForecastData.from_observations(observations, sources, spec)
    months = pd.period_range(observations.index.min(), as_of.to_period("M"), freq="M")
    historical = data.features_at(month_ends(months))
    backtest, performance, choices = evaluate(data, historical, as_of)
    forecasts, fitted, features = latest_forecasts(data, historical, as_of, choices)
    forecasts, backtest, performance, interval_widths = add_forecast_intervals(
        forecasts, backtest, performance, spec.field
    )
    target_source = sources["sources"][spec.source]
    generated = datetime.now(timezone.utc)
    if any(sha256(path.read_bytes()).hexdigest() != input_hashes[path.name] for path in (DATASET_PATH, METADATA_PATH)):
        raise ValueError("Forecast inputs changed during fitting. Rerun using a consistent snapshot.")
    forward = forward_eligible and as_of.date() == generated.astimezone(ZoneInfo("Europe/London")).date()
    metadata = {
        "origin_date": as_of.date().isoformat(),
        "timezone": "Europe/London",
        "generated_at_utc": generated.isoformat(),
        "forecast_run_mode": "forward" if forward else "retrospective",
        "model_version": MODEL_VERSION,
        "forecast_versions": FORECAST_VERSIONS,
        "input_sha256": input_hashes,
        "target": f"{spec.title} (%) from ONS {target_source['series_id']}",
        "target_definition": MEASURES[spec.source].transformation,
        "autoregressive_features": [feature.name for feature in spec.autoregressive_features],
        "horizons_months": HORIZONS,
        "target_month_rule": "Forecast origin calendar month plus horizon, independently for each horizon.",
        "evaluation_type": "Retrospective walk-forward backtesting using revised data and assumed publication delays.",
        "historical_vintages_available": False,
        "limitations": (
            "Historical release dates and first-published values are incomplete. Assumed delays may miss "
            "unusual releases, and saved values can reflect later revisions. The backtest cannot recreate "
            "historical information sets. Interval coverage is sample-dependent. Policy changes, shocks and "
            "overlapping annual rates can make errors larger or more dependent than in calibration."
        ),
        "input_files": [DATASET_PATH.name, METADATA_PATH.name],
        "sources": sources["sources"],
        "assumed_release_delay_months_to_month_end": RELEASE_DELAYS,
        "confirmed_latest_releases": data.confirmed_releases,
        "availability_rule": (
            "End-of-day UK cutoffs. Use the month-end of reference month plus the assumed delay, "
            "overridden by a matching latest ONS release date. Bank Rate uses verified month-ends."
        ),
        "training_rule": (
            "Expand training at each origin. Features are frozen at their own origin dates. "
            "Future-month target labels must have been released by the fitting date. "
            "Each regression fits scaling on its own complete training rows."
        ),
        "minimum_training_observations": MIN_TRAINING_ROWS,
        "validation_start": VALIDATION_START.date().isoformat(),
        "validation_last_allowed_target_release": VALIDATION_CUTOFF.date().isoformat(),
        "final_evaluation_start": EVALUATION_START.date().isoformat(),
        "selection_rule": (
            "Lowest validation MAE on common origins. Ties favour the smaller Ridge alpha and the first "
            "model in persistence, historical mean, autoregression, Ridge order. Choices are frozen "
            "before final evaluation; coefficients continue to be refit as outcomes become available."
        ),
        "ridge_alpha_candidates": RIDGE_ALPHAS,
        "horizon_selections": choices,
        "prediction_intervals": {
            "levels_pct": INTERVAL_LEVELS,
            "calibration_phase": "validation",
            "minimum_errors_per_model_and_horizon": MIN_CALIBRATION_ERRORS,
            "method": (
                "Point forecast plus or minus the empirical percentile of absolute validation "
                "walk-forward errors, using the higher order statistic. Widths are frozen before "
                "final evaluation. Validation errors also inform model and Ridge penalty selection."
            ),
            "coverage_definition": (
                "Percentage of final observations between the bounds, including endpoints."
            ),
            "widths_by_model_and_horizon": interval_widths.to_dict(orient="records"),
        },
        "features_at_forecast_origin": features,
        "fitted_models": fitted,
        "error_definition": "forecast minus actual, in percentage points",
        "relative_improvement_definition": "100 × (1 − model MAE / persistence MAE)",
    }
    prefix = spec.file_prefix
    save_chart(backtest, spec, target_source["series_id"], REPORT_FOLDER / f"{prefix}_forecast_vs_actual.png")
    forecasts.to_csv(DATA_FOLDER / f"{prefix}_forecasts.csv", index=False)
    backtest.to_csv(DATA_FOLDER / f"{prefix}_backtest.csv", index=False)
    performance.to_csv(DATA_FOLDER / f"{prefix}_forecast_performance.csv", index=False)
    (DATA_FOLDER / f"{prefix}_forecast_metadata.json").write_text(
        json.dumps(metadata, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    if forward and archive:
        capture_exports(spec.source)
    print(f"Forecast origin {as_of.date()} (UK). {spec.chart_unit}.")
    print(forecasts.pivot(index="target_month", columns="model", values=f"forecast_{spec.field}_pct")
          .round(3).to_string())
    print("\nFinal retrospective MAE in percentage points (shared origins per horizon):")
    print(performance[performance["phase"] == "final"].pivot(
        index="horizon_months", columns="model", values="mae_pp").round(3).to_string())


def forecast_cli(spec):
    today = datetime.now(ZoneInfo("Europe/London")).date()
    parser = argparse.ArgumentParser(description=f"Run forecasts and backtests for {spec.title}.")
    parser.add_argument("--as-of", type=date.fromisoformat, default=today, help="UK cutoff date (YYYY-MM-DD)")
    args = parser.parse_args()
    if args.as_of > today:
        parser.error("--as-of cannot be in the future.")
    try:
        run(pd.Timestamp(args.as_of), spec)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{spec.title} forecast failed: {error}\n")
