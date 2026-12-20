"""Build and validate a dashboard snapshot inside an isolated output directory."""

import argparse
from datetime import date, datetime
import json
from pathlib import Path
import shutil
from time import monotonic

import pandas as pd

import run_all
from . import economic_analysis, forecast_engine, forecast_uncertainty
from .archive_workflow import SPECS
from .config import DATA_FOLDER, OUTPUT_ROOT, PROJECT_ROOT
from .dashboard_data import INDICATORS, freshness_matches, read_freshness, read_indicator_csv
from .forecast_archive import UK
from .forecast_data import ForecastData, read_inputs
from .forecast_view_data import read_snapshot, snapshot_paths


def read_source(indicator, folder):
    source = indicator.source
    path = folder / source["analysis_file"].name
    frame = read_indicator_csv(path, indicator.period_end, (indicator.headline.column,))
    metadata = read_freshness(folder / source["freshness_file"].name)
    daily = None
    if indicator.key == "bank":
        daily = read_indicator_csv(folder / source["data_file"].name, "date", ("bank_rate_pct",), monthly=False)
    if not freshness_matches(metadata, indicator, frame.iloc[-1], daily.iloc[-1] if daily is not None else None):
        raise ValueError("Validated observations disagree with retrieval metadata.")
    series = daily if daily is not None else frame
    return series, metadata


def freshness_status(key, metadata, today):
    """Use advertised schedules and a conservative age ceiling when checking freshness."""
    bank = key == "bank"
    release = metadata.get("latest_decision_published" if bank else "release_date")
    next_release = metadata.get("next_scheduled_decision" if bank else "next_scheduled_release_date")
    retrieval = pd.Timestamp(metadata["retrieved_at_utc"]).tz_convert(UK).date()
    release = date.fromisoformat(release) if release else None
    scheduled = date.fromisoformat(next_release) if next_release else None
    if (retrieval > today or (release and release > retrieval)
            or (release and scheduled and scheduled <= release)):
        return "inconsistent"
    if bank:
        value = metadata.get("advertised_current_rate_pct")
        if value is not None and value != metadata["latest_daily_bank_rate_pct"]:
            return "inconsistent"
        if release and date.fromisoformat(metadata["latest_daily_observation"]) < release:
            return "stale"
        # Recompute age at the update cutoff, including when inspecting saved metadata.
        latest = pd.Timestamp(metadata["latest_daily_observation"])
        if latest.date() > retrieval:
            return "inconsistent"
        if len(pd.bdate_range(latest + pd.Timedelta(days=1), pd.Timestamp(today) - pd.Timedelta(days=1))) >= 5:
            return "stale"
    else:
        latest = pd.Period(metadata["latest_observation_period"], freq="M")
        advertised = metadata.get("advertised_latest_period")
        if (advertised and advertised != str(latest)) or latest.end_time.date() > retrieval:
            return "inconsistent"
        end = pd.Period(metadata.get("latest_window_end", str(latest)), freq="M")
        limit = 2 if key in ("cpi", "retail") else 3
        if pd.Period(today, freq="M").ordinal - end.ordinal > limit:
            return "stale"
    if scheduled and today > scheduled:
        return "stale"
    if scheduled == today:
        return "release_due_today"
    return "current" if release and scheduled else "schedule_unverified"


def source_report(previous, today):
    report = {}
    for key, indicator in INDICATORS.items():
        try:
            frame, metadata = read_source(indicator, DATA_FOLDER)
            column = "bank_rate_pct" if key == "bank" else indicator.headline.column
            period = "date" if key == "bank" else indicator.period_end
            series = frame.set_index(period)[column]
            entry = {
                "retrieved_at_utc": metadata["retrieved_at_utc"],
                "latest_observation_date": series.index[-1].date().isoformat(),
                "observations": len(series),
                "next_scheduled_release": metadata.get("next_scheduled_release_date") or metadata.get("next_scheduled_decision"),
                "freshness": freshness_status(key, metadata, today), "change": "no_previous_snapshot",
            }
            try:
                old, _ = read_source(indicator, previous)
            except (OSError, ValueError, KeyError, TypeError):
                pass
            else:
                earlier = old.set_index(period)[column]
                if series.index[-1] < earlier.index[-1] or not earlier.index.isin(series.index).all():
                    entry["freshness"] = "regressed"
                    entry["change"] = "observations_missing"
                elif series.index[-1] > earlier.index[-1]:
                    entry["change"] = "new_observations"
                else:
                    entry["change"] = "unchanged" if earlier.equals(series) else "historical_values_changed"
            report[key] = entry
        except (OSError, ValueError, KeyError, TypeError) as error:
            report[key] = {"freshness": "missing_or_invalid", "error": str(error)}
    return report


def seed_saved_inputs(previous):
    """Copy only official inputs and indicator outputs for a network-free check."""
    for indicator in INDICATORS.values():
        for field in ("data_file", "analysis_file", "freshness_file"):
            name = indicator.source[field].name
            shutil.copyfile(previous / name, DATA_FOLDER / name)


def forecast_export_names():
    names = {path.name for key in SPECS for kind, path in snapshot_paths(key).items() if kind != "history"}
    return names | {"uk_forecast_error_periods.csv"}


def copy_forecasts(previous, *, preserve_history, latest_origin=None):
    names = forecast_export_names()
    if not all((previous / name).is_file() for name in names):
        return False
    if latest_origin is not None and any(
        json.loads((previous / f"{spec.file_prefix}_forecast_metadata.json").read_text())["origin_date"]
        > str(latest_origin) for spec in SPECS.values()
    ):
        return False
    for name in names:
        shutil.copyfile(previous / name, DATA_FOLDER / name)
    if preserve_history:
        shutil.copyfile(snapshot_paths("cpi", previous)["history"], DATA_FOLDER / "forecast_history.csv")
    for spec in SPECS.values():
        for suffix in ("_forecast_vs_actual.png", "_uncertainty_comparison.png"):
            name = spec.file_prefix + suffix
            chart = previous.parent / "reports" / name
            if chart.is_file():
                shutil.copyfile(chart, OUTPUT_ROOT / "reports" / name)
    return True


def release_signature(metadata):
    fields = ("release_date", "latest_observation_period", "latest_window_end")
    return {key: [(source["saved_freshness_report"] or {}).get(field) for field in fields]
            for key, source in metadata["sources"].items()}


def reuse_same_origin(previous, origin):
    dataset = previous / economic_analysis.DATASET_PATH.name
    metadata_file = previous / economic_analysis.METADATA_PATH.name
    if (not dataset.is_file() or not metadata_file.is_file()
            or (previous / "forecast_history.csv").exists()
            or dataset.read_bytes() != economic_analysis.DATASET_PATH.read_bytes()):
        return False
    if release_signature(json.loads(metadata_file.read_text())) != release_signature(
        json.loads(economic_analysis.METADATA_PATH.read_text())
    ):
        return False
    if not all((previous / name).is_file() for name in forecast_export_names()):
        return False
    for spec in SPECS.values():
        metadata = json.loads((previous / f"{spec.file_prefix}_forecast_metadata.json").read_text())
        if (metadata.get("origin_date") != str(origin) or metadata.get("forecast_run_mode") != "forward"
                or metadata.get("model_version") != forecast_engine.MODEL_VERSION
                or metadata.get("forecast_versions") != forecast_engine.FORECAST_VERSIONS):
            return False
    return copy_forecasts(previous, preserve_history=False)


def forecast_readiness(origin):
    """Gate the established fixed-lag models without substituting unreleased inputs."""
    observations, metadata = read_inputs()
    cutoff = pd.Timestamp(origin)
    result = {}
    for key, spec in SPECS.items():
        data = ForecastData.from_observations(observations, metadata, spec)
        features = data.features_at([cutoff]).iloc[0]
        known = data.known_targets(cutoff)
        result[key] = {
            "missing_features": features.index[features.isna()].tolist(),
            "latest_eligible_month": str(known.index[-1]) if not known.empty else None,
            "latest_eligible_value_pct": float(known.iloc[-1]) if not known.empty else None,
        }
    return result


def prepare_forecasts(previous, origin, offline, allow_reuse, step):
    readiness = step("forecast_availability", lambda: forecast_readiness(origin))
    pending = any(result["missing_features"] or result["latest_eligible_month"] is None
                  for result in readiness.values())
    reused = False
    if pending:
        status = "older_forecast" if step("carry_previous_forecasts", lambda: copy_forecasts(
            previous, preserve_history=True, latest_origin=origin
        )) else "unavailable"
    else:
        if allow_reuse and not offline:
            reused = step("check_reusable_forecasts", lambda: reuse_same_origin(previous, origin))
        if not reused:
            for indicator, spec in SPECS.items():
                step(f"forecast_{indicator}", lambda spec=spec: forecast_engine.run(
                    pd.Timestamp(origin), spec, archive=False, forward_eligible=not offline,
                ))
            step("prediction_intervals", lambda: forecast_uncertainty.main(archive=False))
        status = "current"
    details = {"state": status, "attempted_origin": str(origin), "indicators": readiness}
    if status == "older_forecast":
        details["saved_origins"] = {key: json.loads(
            (DATA_FOLDER / f"{spec.file_prefix}_forecast_metadata.json").read_text()
        )["origin_date"] for key, spec in SPECS.items()}
    (DATA_FOLDER / "forecast_status.json").write_text(json.dumps(details, indent=2) + "\n", encoding="utf-8")
    return status, reused


def correlations():
    data = pd.read_csv(economic_analysis.DATASET_PATH, usecols=economic_analysis.ANALYSIS_COLUMNS)
    rows = []
    for method in economic_analysis.METHODS:
        coefficients, counts = economic_analysis.correlation_matrix(data, method)
        for x in coefficients.columns:
            for y in coefficients.index:
                rows.append({"method": method, "x": x, "y": y, "correlation": coefficients.loc[y, x],
                             "paired_months": counts.loc[y, x]})
    pd.DataFrame(rows).to_csv(DATA_FOLDER / "uk_macro_correlations.csv", index=False)


def build(previous, offline, allow_reuse):
    if OUTPUT_ROOT == PROJECT_ROOT:
        raise ValueError("The update worker requires an isolated output directory.")
    state = {"steps": [], "sources": {}, "pipelines": []}
    details = OUTPUT_ROOT / "worker.json"

    def step(name, action):
        start = monotonic()
        entry = {"step": name, "status": "running"}
        state["steps"].append(entry)
        try:
            result = action()
            entry["status"] = "ok"
            return result
        except Exception as error:
            entry.update(status="failed", error=f"{type(error).__name__}: {error}")
            raise
        finally:
            entry["seconds"] = round(monotonic() - start, 3)
            details.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")

    origin = datetime.now(UK).date()
    if offline:
        saved = json.loads((previous / "uk_inflation_forecast_metadata.json").read_text())
        origin = date.fromisoformat(saved["origin_date"])
        step("load_saved_indicator_exports", lambda: seed_saved_inputs(previous))
    else:
        def collect():
            result = run_all.main(archive=False, outcomes=state["pipelines"])
            state["sources"] = source_report(previous, origin)
            if result:
                raise ValueError("One or more indicator pipelines failed. See the update log.")
        step("retrieve_and_validate_sources", collect)

    def validate_sources():
        state["sources"] = source_report(previous, origin)
        unacceptable = {"stale", "regressed", "missing_or_invalid", "inconsistent"}
        errors = [key for key, report in state["sources"].items() if report["freshness"] in unacceptable]
        if errors:
            raise ValueError("Source validation failed for " + ", ".join(errors))
    step("verify_source_freshness", validate_sources)
    step("unified_dataset", economic_analysis.main)
    step("economic_analysis", correlations)

    status, reused = prepare_forecasts(previous, origin, offline, allow_reuse, step)
    state["forecast_exports_reused"] = reused
    state["forecast_status"] = status
    state["forecast_origin"] = str(origin)
    if status != "unavailable":
        step("validate_dashboard_exports", lambda: [read_snapshot(key, snapshot_paths(key)) for key in SPECS])
    else:
        step("validate_dashboard_exports", lambda: json.loads((DATA_FOLDER / "forecast_status.json").read_text()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous", type=Path)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--allow-reuse", action="store_true")
    args = parser.parse_args()
    build(args.previous, args.offline, args.allow_reuse)
