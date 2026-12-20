"""Append-only local SQLite storage and first-observed forecast scoring."""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sqlite3
from statistics import mean
from zoneinfo import ZoneInfo

from .config import PROJECT_ROOT


ARCHIVE_PATH = PROJECT_ROOT / "data" / "forecast_archive.sqlite3"
UK = ZoneInfo("Europe/London")
TABLES = ("forecast_snapshots", "forecasts", "prediction_intervals", "ons_snapshots", "outcomes")
IDENTITY = ("indicator", "origin_date", "horizon_months", "model", "model_version", "snapshot_id")
POINT_FIELDS = ("target_month", "forecast_pct", "selected_on_validation",
                "latest_observation_month", "latest_observation_pct")


def utc_stamp(value=None):
    value = datetime.now(timezone.utc) if value is None else datetime.fromisoformat(value)
    if value.tzinfo is None:
        raise ValueError("Archive timestamps must include a timezone.")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def before_target(stamp, month):
    return datetime.fromisoformat(stamp).astimezone(UK).date().isoformat() < f"{month}-01"


def canonical_json(value):
    return json.dumps(value, sort_keys=True, allow_nan=False)


@contextmanager
def connect(path=ARCHIVE_PATH, *, writable=False):
    path = Path(path)
    if writable:
        connection = sqlite3.connect(path, timeout=15)
    else:
        connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=15)
    connection.row_factory = sqlite3.Row
    try:
        if writable:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA recursive_triggers = ON")
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                initialize(connection)
            elif version != 1:
                raise ValueError(f"Unsupported forecast archive schema version {version}.")
        yield connection
    finally:
        connection.close()


def initialize(connection):
    schema = Path(__file__).with_name("forecast_archive_schema.sql").read_text(encoding="utf-8")
    triggers = []
    for table in TABLES:
        for action in ("UPDATE", "DELETE"):
            triggers.append(f"""
                CREATE TRIGGER IF NOT EXISTS {table}_no_{action.lower()}
                BEFORE {action} ON {table}
                BEGIN SELECT RAISE(ABORT, 'The forecast archive is append-only'); END;
            """)
    connection.executescript("BEGIN IMMEDIATE;\n" + schema + "".join(triggers) + "PRAGMA user_version = 1; COMMIT;")


def same_values(existing, incoming, keys):
    for key in keys:
        value = incoming[key]
        if isinstance(value, float):
            same = math.isclose(existing[key], value, rel_tol=0, abs_tol=1e-10)
        else:
            same = existing[key] == value
        if not same:
            return False
    return True


def insert_row(connection, table, row):
    columns = ", ".join(row)
    parameters = ", ".join("?" for _ in row)
    return connection.execute(f"INSERT INTO {table} ({columns}) VALUES ({parameters})", tuple(row.values())).lastrowid


@contextmanager
def write_transaction(connection):
    """Join an update transaction or own one for a standalone archive operation."""
    if connection.in_transaction:
        yield
    else:
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            yield


def archive_predictions(connection, snapshot_id, sources, predictions, *, generation_at, provenance,
                        point_hash, metadata_hash, input_hashes=None, now=None):
    """Insert complete point batches and any new interval variants in one transaction."""
    stamp = utc_stamp(now)
    generation = utc_stamp(generation_at) if generation_at else None
    if generation and generation > stamp:
        raise ValueError("Forecast generation cannot follow its archive timestamp.")
    inserted_points = inserted_intervals = 0
    with write_transaction(connection):
        connection.execute("INSERT INTO forecast_snapshots VALUES (?, ?) ON CONFLICT DO NOTHING",
                           (snapshot_id, canonical_json(sources)))
        for prediction in predictions:
            point = {**prediction["point"], "snapshot_id": snapshot_id}
            month = point["target_month"]
            existing = connection.execute(
                "SELECT * FROM forecasts WHERE " + " AND ".join(f"{key}=?" for key in IDENTITY),
                tuple(point[key] for key in IDENTITY),
            ).fetchone()
            if existing is None:
                existing_id = insert_row(connection, "forecasts", {
                    **point, "generation_at_utc": generation, "archived_at_utc": stamp, "provenance": provenance,
                    "forward_verified": int(before_target(stamp, month)),
                    "point_export_sha256": point_hash, "metadata_sha256": metadata_hash,
                    "input_sha256_json": canonical_json(input_hashes) if input_hashes else None,
                })
                inserted_points += 1
            else:
                if not same_values(existing, point, POINT_FIELDS):
                    raise ValueError("An archived forecast with this identity already has different values.")
                existing_id = existing["id"]

            for interval in prediction["intervals"]:
                if not interval["lower_pct"] <= point["forecast_pct"] <= interval["upper_pct"]:
                    raise ValueError("The prediction interval must contain the point forecast.")
                saved = connection.execute(
                    "SELECT * FROM prediction_intervals WHERE forecast_id=? AND method=? AND nominal_level_pct=?",
                    (existing_id, interval["method"], interval["nominal_level_pct"]),
                ).fetchone()
                if saved is not None:
                    if not same_values(saved, interval, ("lower_pct", "upper_pct", "calibration_n")):
                        raise ValueError("An archived interval already has different values.")
                    continue
                insert_row(connection, "prediction_intervals", {
                    **interval, "forecast_id": existing_id, "archived_at_utc": stamp,
                    "forward_verified": int(before_target(stamp, month)),
                })
                inserted_intervals += 1
    return inserted_points, inserted_intervals


def record_outcomes(connection, indicator, freshness, source_hash, values, *, now=None):
    """Record only changed outcomes from newer snapshots for archived target months."""
    stamp = utc_stamp(now)
    retrieved = utc_stamp(freshness["retrieved_at_utc"])
    if retrieved > stamp:
        raise ValueError("The observation retrieval timestamp is in the future.")
    first_observed = revisions = 0
    with write_transaction(connection):
        last_batch = connection.execute("""
            SELECT * FROM ons_snapshots WHERE indicator=? ORDER BY retrieved_at_utc DESC LIMIT 1
        """, (indicator,)).fetchone()
        if last_batch and retrieved <= last_batch["retrieved_at_utc"]:
            if retrieved == last_batch["retrieved_at_utc"] and source_hash != last_batch["source_sha256"]:
                raise ValueError("An observation export changed without a new retrieval timestamp.")
            return 0, 0
        batch_id = insert_row(connection, "ons_snapshots", {
            "indicator": indicator, "series_id": freshness["series_id"], "retrieved_at_utc": retrieved,
            "recorded_at_utc": stamp, "source_sha256": source_hash, "freshness_json": canonical_json(freshness),
        })
        targets = connection.execute("SELECT DISTINCT target_month FROM forecasts WHERE indicator=?", (indicator,))
        for (target,) in targets:
            if target not in values:
                continue
            actual = float(values[target])
            if not math.isfinite(actual):
                raise ValueError("A matched outcome is non-finite.")
            if f"{target}-01" >= datetime.fromisoformat(retrieved).astimezone(UK).date().replace(day=1).isoformat():
                raise ValueError("The ONS snapshot reports an outcome before its target month ended.")
            last = connection.execute("""
                SELECT actual_pct FROM outcomes WHERE indicator=? AND target_month=? ORDER BY id DESC LIMIT 1
            """, (indicator, target)).fetchone()
            if last and math.isclose(last["actual_pct"], actual, rel_tol=0, abs_tol=1e-10):
                continue
            insert_row(connection, "outcomes", {"snapshot_id": batch_id, "indicator": indicator,
                                               "target_month": target, "actual_pct": actual})
            revisions += int(last is not None)
            first_observed += int(last is None)
    return first_observed, revisions


def track_records(connection, indicator, horizon, model, method, level):
    """Return one row per point forecast with its first observed and latest outcome."""
    return [dict(row) for row in connection.execute("""
        WITH historical AS (
            SELECT target_month, MIN(id) AS first_id, MAX(id) AS last_id, COUNT(*) - 1 AS revisions
            FROM outcomes WHERE indicator=? GROUP BY target_month
        )
        SELECT f.*, i.lower_pct, i.upper_pct, i.method, i.nominal_level_pct,
               i.forward_verified AS interval_forward_verified,
               first.actual_pct AS first_observed_pct, latest.actual_pct AS latest_observed_pct,
               b.retrieved_at_utc AS first_outcome_retrieved_at_utc, historical.revisions,
               f.forecast_pct - first.actual_pct AS error_pp,
               CASE WHEN first.id IS NULL THEN 'Pending' ELSE 'Evaluated' END AS status
        FROM forecasts f
        LEFT JOIN prediction_intervals i ON i.forecast_id=f.id AND i.method=? AND i.nominal_level_pct=?
        LEFT JOIN historical ON historical.target_month=f.target_month
        LEFT JOIN outcomes first ON first.id=historical.first_id
        LEFT JOIN outcomes latest ON latest.id=historical.last_id
        LEFT JOIN ons_snapshots b ON b.id=first.snapshot_id
        WHERE f.indicator=? AND f.horizon_months=? AND f.model=?
        ORDER BY f.target_month, f.archived_at_utc, f.id
    """, (indicator, method, level, indicator, horizon, model))]


def outcome_history(connection, indicator):
    return [dict(row) for row in connection.execute("""
        SELECT o.target_month, o.actual_pct, b.series_id, b.retrieved_at_utc, b.recorded_at_utc,
               CASE WHEN ROW_NUMBER() OVER (PARTITION BY o.target_month ORDER BY o.id)=1
                    THEN 'First observed' ELSE 'Observed revision' END AS observation_kind
        FROM outcomes o JOIN ons_snapshots b ON b.id=o.snapshot_id
        WHERE o.indicator=? ORDER BY o.target_month, o.id
    """, (indicator,))]


def track_metrics(rows):
    """Score each eligible point once and use a separate denominator for interval hits."""
    evaluated = [row for row in rows if row["forward_verified"] and row["error_pp"] is not None]
    errors = [row["error_pp"] for row in evaluated]
    intervals = [row for row in evaluated if row["interval_forward_verified"]]
    return {
        "n_forecasts": len(errors),
        "mae_pp": mean(map(abs, errors)) if errors else None,
        "rmse_pp": math.sqrt(mean(e ** 2 for e in errors)) if errors else None,
        "bias_pp": mean(errors) if errors else None,
        "n_intervals": len(intervals),
        "coverage_pct": 100 * mean(row["lower_pct"] <= row["first_observed_pct"] <= row["upper_pct"]
                                   for row in intervals) if intervals else None,
    }
