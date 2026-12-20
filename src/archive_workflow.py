"""Capture saved forecasts and match them to official local ONS snapshots."""

import argparse
from contextlib import nullcontext
from datetime import datetime
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sqlite3

import numpy as np
import pandas as pd

from .config import CPI, DATA_FOLDER, GDP
from .dashboard_data import read_freshness, read_indicator_csv
from .forecast_archive import ARCHIVE_PATH, UK, archive_predictions, canonical_json, connect, record_outcomes, utc_stamp
from .forecast_data import GDP as GDP_SPEC, INFLATION
from .forecast_intervals import INTERVAL_LEVELS
from .forecast_models import MODEL_NAMES


SPECS = {"cpi": INFLATION, "gdp": GDP_SPEC}
ONS = {"cpi": CPI, "gdp": GDP}
MODEL_VERSION = "forecast-engine-v1"
LEGACY_ORIGIN = "2026-12-20"


def capture_exports(indicator, *, legacy=False, adaptive=None, path=ARCHIVE_PATH, folder=DATA_FOLDER, connection=None):
    spec = SPECS[indicator]
    csv_bytes = (folder / f"{spec.file_prefix}_forecasts.csv").read_bytes()
    metadata_bytes = (folder / f"{spec.file_prefix}_forecast_metadata.json").read_bytes()
    metadata = json.loads(metadata_bytes)
    generation = metadata.get("generated_at_utc")
    origin = metadata["origin_date"]
    if legacy:
        if origin != LEGACY_ORIGIN or generation is not None:
            raise ValueError("Legacy import requires the original December 2026 export without a generation timestamp.")
    elif metadata.get("forecast_run_mode") != "forward":
        return 0, 0
    else:
        timestamp = datetime.fromisoformat(generation)
        if timestamp.tzinfo is None or timestamp.astimezone(UK).date().isoformat() != origin:
            raise ValueError("A forward forecast's origin must match its recorded UK generation date.")

    points = pd.read_csv(BytesIO(csv_bytes))
    identity = ["model", "horizon_months"]
    expected = {(model, horizon) for model in MODEL_NAMES for horizon in (1, 3, 6, 12)}
    keys = set(points[identity].itertuples(index=False, name=None))
    if keys != expected or len(points) != len(expected) or not points["origin_date"].eq(origin).all():
        raise ValueError("Forecast export has inconsistent origins, horizons or models.")
    if adaptive is not None:
        adaptive = adaptive.loc[adaptive["indicator"].eq(indicator)]
        if adaptive.duplicated([*identity, "method", "nominal_level_pct"]).any():
            raise ValueError("Duplicate adaptive interval rows.")

    predictions = []
    for row in points.to_dict(orient="records"):
        horizon, model = row["horizon_months"], row["model"]
        target = str(pd.Period(origin, freq="M") + horizon)
        choice = metadata["horizon_selections"][str(horizon)]["selected_model"]
        latest_month = row[f"latest_{spec.field}_reference_month"]
        latest_value = row[f"latest_{spec.field}_pct"]
        forecast = row[f"forecast_{spec.field}_pct"]
        if (row["target_month"] != target or row["selected_on_validation"] != (model == choice)
                or pd.Period(latest_month, freq="M").end_time.date().isoformat() > origin
                or not np.isfinite([forecast, latest_value]).all()):
            raise ValueError("Forecast target, baseline observation or model selection is inconsistent.")
        point = {
            "indicator": indicator, "origin_date": origin, "target_month": target, "horizon_months": horizon,
            "model": model, "model_version": metadata.get("model_version", MODEL_VERSION), "forecast_pct": forecast,
            "selected_on_validation": int(model == choice), "latest_observation_month": latest_month,
            "latest_observation_pct": latest_value,
        }
        intervals = [{
            "method": "fixed", "nominal_level_pct": level, "lower_pct": row[f"pi{level}_lower_pct"],
            "upper_pct": row[f"pi{level}_upper_pct"], "calibration_n": row["interval_calibration_n"],
        } for level in INTERVAL_LEVELS]
        if adaptive is not None:
            matching = adaptive.loc[adaptive["model"].eq(model) & adaptive["horizon_months"].eq(horizon)]
            for item in matching.to_dict(orient="records"):
                interval_origin = pd.Timestamp(item["origin_date"]).date().isoformat()
                calibration_date = pd.Timestamp(item["latest_calibration_release"]).date().isoformat()
                if (interval_origin != origin or item["target_month"] != target
                        or not np.isclose(item["forecast_pct"], forecast, rtol=0, atol=1e-10)
                        or calibration_date > origin):
                    raise ValueError("Adaptive interval does not match the archived forecast or its cutoff.")
                if item["method"] != "fixed":
                    intervals.append({key: item[key] for key in (
                        "method", "nominal_level_pct", "lower_pct", "upper_pct", "calibration_n"
                    )})
        predictions.append({"point": point, "intervals": intervals})

    # The saved source retrieval provenance identifies the same input snapshot on a rerun.
    # Exact input hashes are available for newer generations; legacy files never recorded them.
    sources = metadata["sources"]
    if generation:
        for source in sources.values():
            retrieved = (source.get("saved_freshness_report") or {}).get("retrieved_at_utc")
            if retrieved and utc_stamp(retrieved) > utc_stamp(generation):
                raise ValueError("A source snapshot was retrieved after the forecast generation time.")
    snapshot = sha256(canonical_json(sources).encode()).hexdigest()
    with (nullcontext(connection) if connection is not None else connect(path, writable=True)) as archive:
        return archive_predictions(
            archive, snapshot, sources, predictions, generation_at=generation,
            provenance="legacy_import" if legacy else "live_generation",
            point_hash=sha256(csv_bytes).hexdigest(), metadata_hash=sha256(metadata_bytes).hexdigest(),
            input_hashes=metadata.get("input_sha256"),
        )


def sync_indicator(indicator, *, path=ARCHIVE_PATH, source=None, connection=None):
    """Read a validated official export and retain first observations and later changes."""
    source = ONS[indicator] if source is None else source
    freshness = read_freshness(source["freshness_file"])
    content = source["data_file"].read_bytes()
    column = source["value_column"]
    frame = read_indicator_csv(BytesIO(content), "date", (column,))
    months = frame["date"].dt.to_period("M")
    latest = str(months.iloc[-1])
    if (freshness["series_id"] != source["series_id"] or freshness["latest_observation_period"] != latest
            or freshness["latest_observation_date"] != frame["date"].iloc[-1].date().isoformat()
            or freshness.get("advertised_latest_period") not in (None, latest)):
        raise ValueError("ONS CSV and retrieval metadata disagree.")
    retrieved_date = pd.Timestamp(freshness["retrieved_at_utc"]).tz_convert(UK).date()
    release = freshness.get("release_date")
    if release and not months.iloc[-1].end_time.date() <= datetime.fromisoformat(release).date() <= retrieved_date:
        raise ValueError("ONS release date conflicts with its observation or retrieval date.")
    values = frame[column]
    if indicator == "gdp":
        if values.le(0).any() or values.isna().any():
            raise ValueError("GDP growth requires positive index observations.")
        values = 100 * (values / values.shift(12) - 1)
    observed = {str(month): value for month, value in zip(months, values) if pd.notna(value)}
    with (nullcontext(connection) if connection is not None else connect(path, writable=True)) as archive:
        return record_outcomes(archive, indicator, freshness, sha256(content).hexdigest(), observed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("import-december-2026", "update-outcomes"))
    parser.add_argument("--db", type=Path, default=ARCHIVE_PATH)
    args = parser.parse_args()
    try:
        if args.action == "import-december-2026":
            latest = pd.read_csv(DATA_FOLDER / "uk_forecast_uncertainty_latest.csv")
            for indicator in SPECS:
                points, intervals = capture_exports(indicator, legacy=True, adaptive=latest, path=args.db)
                print(f"{indicator}: {points} forecasts and {intervals} intervals added.")
        else:
            for indicator in SPECS:
                first, revisions = sync_indicator(indicator, path=args.db)
                print(f"{indicator}: {first} first observed outcomes and {revisions} observed revisions added.")
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError) as error:
        parser.exit(1, f"Forecast archive: {error}\n")


if __name__ == "__main__":
    main()
