"""Manage staged updates, atomic dashboard publication and local archive backups."""

import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

import pandas as pd

from .archive_workflow import ONS, SPECS, capture_exports, sync_indicator
from .config import PROJECT_ROOT
from .forecast_archive import ARCHIVE_PATH, connect, utc_stamp, write_transaction
from .snapshot_manifest import verify_manifest, write_manifest


UPDATE_ROOT = PROJECT_ROOT / ".updates"
WORKER_TIMEOUT = 600


@contextmanager
def update_lock(root):
    root.mkdir(parents=True, exist_ok=True)
    with (root / "update.lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("Another update, backup or restore is already running.") from error
        yield


def atomic_json(path, content):
    temporary = path.with_name("." + path.name + "." + uuid4().hex)
    try:
        with temporary.open("w", encoding="utf-8") as file:
            json.dump(content, file, indent=2, allow_nan=False)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def latest_publication(path=ARCHIVE_PATH):
    if not path.is_file():
        return None
    with connect(path) as db:
        table = db.execute("SELECT 1 FROM sqlite_master WHERE name='update_publications' AND type='table'").fetchone()
        if table is None:
            return None
        row = db.execute("SELECT snapshot_id, published_at_utc FROM update_publications ORDER BY id DESC LIMIT 1").fetchone()
        return dict(row) if row else None


def published_data(root=UPDATE_ROOT, path=ARCHIVE_PATH):
    publication = latest_publication(path)
    if publication:
        identifier = publication["snapshot_id"]
        if len(identifier) != 32 or any(char not in "0123456789abcdef" for char in identifier):
            raise ValueError("Invalid published snapshot identifier.")
        folder = root / "snapshots" / identifier / "data"
        if not folder.is_dir():
            raise FileNotFoundError(f"Published snapshot {identifier} is missing.")
        if (folder / "manifest.json").is_file():
            manifest = verify_manifest(folder, "managed")
            if manifest["published_at_utc"] != publication["published_at_utc"]:
                raise ValueError("Published snapshot and archive timestamps disagree.")
        elif not (folder / "uk_macro_monthly_analysis.csv").is_file():
            raise FileNotFoundError("Legacy published snapshot is incomplete.")
        return folder, publication["published_at_utc"]
    return None, None


def archived_exports(folder, archive):
    """Allow reuse only when both exact point CSVs already have forward archive records."""
    if not archive.is_file():
        return False
    with connect(archive) as db:
        for indicator, spec in SPECS.items():
            path = folder / f"{spec.file_prefix}_forecasts.csv"
            if not path.is_file():
                return False
            digest = sha256(path.read_bytes()).hexdigest()
            count = db.execute(
                "SELECT COUNT(*) FROM forecasts WHERE indicator=? AND point_export_sha256=? AND forward_verified=1",
                (indicator, digest),
            ).fetchone()[0]
            if count != 16:
                return False
    return True


def run_worker(stage, previous, offline, allow_reuse, log):
    args = [sys.executable, "-B", "-m", "src.update_worker", str(previous)]
    if offline:
        args.append("--offline")
    if allow_reuse:
        args.append("--allow-reuse")
    environment = {
        **os.environ, "UK_MACROPREDICT_OUTPUT_ROOT": str(stage), "MPLBACKEND": "Agg",
        "MPLCONFIGDIR": str(stage.parent.parent / "matplotlib"),
    }
    with log.open("w", encoding="utf-8") as output:
        process = subprocess.run(args, cwd=PROJECT_ROOT, env=environment, stdout=output,
                                 stderr=subprocess.STDOUT, timeout=WORKER_TIMEOUT)
    if process.returncode:
        raise RuntimeError(f"Snapshot build failed with exit status {process.returncode}. See {log}.")


def commit_archive(folder, db, reused):
    counts = {}
    adaptive = pd.read_csv(folder / "uk_forecast_uncertainty_latest.csv") if not reused else None
    for indicator in SPECS:
        if not reused:
            metadata = json.loads((folder / f"{SPECS[indicator].file_prefix}_forecast_metadata.json").read_text())
            if metadata.get("forecast_run_mode") != "forward":
                raise ValueError("A retrospective run cannot be published as a forward update.")
            points, intervals = capture_exports(indicator, adaptive=adaptive, folder=folder, connection=db)
        else:
            points, intervals = 0, 0
        source = ONS[indicator].copy()
        for key in ("data_file", "freshness_file"):
            source[key] = folder / source[key].name
        outcomes, revisions = sync_indicator(indicator, source=source, connection=db)
        counts[indicator] = {"new_forecasts": points, "new_intervals": intervals,
                             "first_observed_outcomes": outcomes, "observed_revisions": revisions}
    return counts


def publish(stage, destination, summary, archive, started):
    """Commit the archive and visibility pointer together, after placing the full snapshot."""
    stage.replace(destination)
    with connect(archive, writable=True) as db, write_transaction(db):
        skip_forecast_capture = (summary.get("forecast_exports_reused", False)
                                 or summary.get("forecast_status") in ("older_forecast", "unavailable"))
        counts = commit_archive(destination / "data", db, skip_forecast_capture)
        stamp = utc_stamp()
        write_manifest(destination / "data", stamp, kind="managed")
        summary.update(status="published", published_at_utc=stamp, finished_at_utc=stamp,
                       elapsed_seconds=round(monotonic() - started, 3), archive=counts)
        atomic_json(destination / "update_summary.json", summary)
        db.execute("""
            CREATE TABLE IF NOT EXISTS update_publications (
                id INTEGER PRIMARY KEY, snapshot_id TEXT NOT NULL UNIQUE, published_at_utc TEXT NOT NULL
            )
        """)
        db.execute("INSERT INTO update_publications (snapshot_id, published_at_utc) VALUES (?, ?)",
                   (destination.name, stamp))


def update(*, offline=False, root=UPDATE_ROOT, archive=ARCHIVE_PATH, base_data=PROJECT_ROOT / "data",
           worker=run_worker, publisher=publish):
    started = monotonic()
    identifier = uuid4().hex
    with update_lock(root):
        logs, snapshots = root / "logs", root / "snapshots"
        logs.mkdir(exist_ok=True)
        snapshots.mkdir(exist_ok=True)
        log = logs / f"{identifier}.log"
        summary = {
            "update_id": identifier, "started_at_utc": utc_stamp(), "mode": "offline_check" if offline else "online",
            "log": str(log), "steps": [], "sources": {},
        }
        with TemporaryDirectory(prefix=".build-", dir=snapshots) as directory:
            stage = Path(directory)
            for folder in ("data", "reports"):
                (stage / folder).mkdir()
            try:
                from_folder, _ = published_data(root, archive)
                try:
                    previous = from_folder or base_data
                    worker(stage, previous, offline, not offline and archived_exports(previous, archive), log)
                finally:
                    details = stage / "worker.json"
                    if details.is_file():
                        summary.update(json.loads(details.read_text(encoding="utf-8")))
                if offline:
                    summary["status"] = "verified_offline"
                else:
                    publisher(stage, snapshots / identifier, summary, archive, started)
            except Exception as error:
                summary.update(status="failed", error=f"{type(error).__name__}: {error}")
            if summary["status"] != "published":
                summary.update(finished_at_utc=utc_stamp(), elapsed_seconds=round(monotonic() - started, 3))
            atomic_json(root / "last_attempt.json", summary)
        return summary


def check_database(connection):
    if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or connection.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("The archive failed its SQLite integrity checks.")
    required = {"forecasts", "prediction_intervals", "outcomes", "forecast_snapshots", "ons_snapshots"}
    tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not required <= tables:
        raise ValueError("This file does not contain a forecast archive.")


def copy_archive(source, destination):
    """Create a verified SQLite backup without overwriting a destination."""
    source, destination = Path(source), Path(destination)
    if not source.is_file():
        raise FileNotFoundError(source)
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation prevents accidentally overwriting an existing archive or backup.
    destination.touch(exist_ok=False)
    try:
        with connect(source) as original, closing(sqlite3.connect(destination)) as target:
            check_database(original)
            original.backup(target)
            check_database(target)
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
    return destination


def status(root=UPDATE_ROOT, path=ARCHIVE_PATH):
    last = root / "last_attempt.json"
    publication = latest_publication(path)
    return {"last_successful_update": publication,
            "last_attempt": json.loads(last.read_text(encoding="utf-8")) if last.is_file() else None,
            "archive_exists": path.is_file()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    run = subcommands.add_parser("update", help="build and publish a complete project update")
    run.add_argument("--offline", action="store_true", help="verify with saved inputs; leave the dashboard and archive untouched")
    subcommands.add_parser("status", help="show the previous attempt and last published update")
    backup = subcommands.add_parser("backup-archive", help="make a checked, non-overwriting SQLite backup")
    backup.add_argument("destination", type=Path, nargs="?")
    restore = subcommands.add_parser("restore-archive", help="restore a backup to a new file")
    restore.add_argument("source", type=Path)
    restore.add_argument("--into", type=Path, default=ARCHIVE_PATH)
    args = parser.parse_args()
    try:
        if args.command == "update":
            summary = update(offline=args.offline)
            print(json.dumps(summary, indent=2))
            return int(summary["status"] == "failed")
        if args.command == "status":
            print(json.dumps(status(), indent=2))
        else:
            with update_lock(UPDATE_ROOT):
                if args.command == "backup-archive":
                    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
                    destination = args.destination or UPDATE_ROOT / "backups" / f"forecast_archive_{stamp}.sqlite3"
                    print(copy_archive(ARCHIVE_PATH, destination))
                else:
                    print(copy_archive(args.source, args.into))
        return 0
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
        parser.exit(1, f"Project update: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
