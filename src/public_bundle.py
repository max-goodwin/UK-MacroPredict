"""Build an allowlisted public dashboard bundle from a verified local publication."""

import argparse
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

import pandas as pd

from .config import BANK_RATE
from .dashboard_data import INDICATORS
from .forecast_archive import ARCHIVE_PATH, connect, outcome_history, track_records
from .forecast_engine import HORIZONS
from .forecast_intervals import INTERVAL_LEVELS
from .forecast_models import MODEL_NAMES
from .forecast_uncertainty import METHODS
from .forecast_view_data import read_snapshot, snapshot_paths
from .project_update import published_data
from .snapshot_manifest import verify_manifest, write_manifest
from .update_worker import read_source

TRACK_FIELDS = (
    "indicator", "target_month", "origin_date", "horizon_months", "model", "model_version", "forecast_pct",
    "lower_pct", "upper_pct", "selection_method", "selection_level", "first_observed_pct", "latest_observed_pct",
    "error_pp", "status", "provenance", "generation_at_utc", "archived_at_utc", "forward_verified",
    "interval_forward_verified", "first_outcome_retrieved_at_utc", "revisions",
)
OUTCOME_FIELDS = ("indicator", "target_month", "actual_pct", "series_id", "retrieved_at_utc", "observation_kind")


def export_track_record(folder, archive):
    observations, outcomes = [], []
    with connect(archive) as connection:
        for key in ("cpi", "gdp"):
            for horizon in HORIZONS:
                for model in MODEL_NAMES:
                    for method in METHODS:
                        for level in INTERVAL_LEVELS:
                            observations.extend(
                                {**row, "selection_method": method, "selection_level": level}
                                for row in track_records(connection, key, horizon, model, method, level)
                            )
            outcomes.extend({**row, "indicator": key} for row in outcome_history(connection, key))
    pd.DataFrame(observations).reindex(columns=TRACK_FIELDS).to_csv(folder / "forecast_track_record.csv", index=False)
    pd.DataFrame(outcomes).reindex(columns=OUTCOME_FIELDS).to_csv(folder / "forecast_outcomes.csv", index=False)


def public_files(source):
    names = {indicator.source[field].name for indicator in INDICATORS.values()
             for field in ("analysis_file", "freshness_file")}
    names.add(BANK_RATE["data_file"].name)
    names.update(("uk_macro_monthly_analysis.csv", "uk_macro_monthly_metadata.json", "uk_macro_correlations.csv"))
    from .forecast_view_data import forecast_status

    status = forecast_status(source)
    if (source / "forecast_status.json").is_file():
        names.add("forecast_status.json")
    if status.get("state") != "unavailable":
        for key in ("cpi", "gdp"):
            names.update(path.name for path in snapshot_paths(key, source).values())
        names.add("uk_forecast_error_periods.csv")
    return names


def build_public_bundle(destination, *, archive=ARCHIVE_PATH):
    source, stamp = published_data(path=archive)
    if source is None:
        raise ValueError("Run a managed update before exporting a public bundle.")
    if destination.exists():
        raise FileExistsError("Choose a new output directory for the public bundle.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent, prefix=".public-build-") as directory:
        stage = Path(directory)
        for name in sorted(public_files(source)):
            shutil.copyfile(source / name, stage / name)
        for indicator in INDICATORS.values():
            read_source(indicator, stage)
        from .forecast_view_data import forecast_status
        if forecast_status(stage).get("state") != "unavailable":
            for key in ("cpi", "gdp"):
                read_snapshot(key, snapshot_paths(key, stage))
        export_track_record(stage, archive)
        private = re.compile(rb"/(?:Users|home)/[^/\s]+/|-----BEGIN [A-Z ]*PRIVATE KEY-----|ghp_[A-Za-z0-9]{30,}")
        for path in stage.iterdir():
            if private.search(path.read_bytes()):
                raise ValueError(f"Public export {path.name} contains a local path or credential pattern.")
        write_manifest(stage, stamp, kind="public")
        verify_manifest(stage, "public")
        stage.rename(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    arguments = parser.parse_args()
    build_public_bundle(arguments.destination)
    print(f"Exported {sum(path.stat().st_size for path in arguments.destination.iterdir()):,} bytes.")
