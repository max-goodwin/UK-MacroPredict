"""Offline checks for the complete update transaction and provider retries."""

from datetime import date
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import pandas as pd
import requests
from streamlit.testing.v1 import AppTest

from src import collection, project_update, update_worker
from src.archive_workflow import SPECS
from src.config import PROJECT_ROOT
from src.dashboard_data import INDICATORS
from src.forecast_archive import archive_predictions, connect
from src.forecast_models import MODEL_NAMES
from src.project_update import archived_exports, copy_archive, published_data, status, update, update_lock


class NetworkTests(unittest.TestCase):
    def test_timeouts_retry_and_keep_connect_and_read_timeouts(self):
        good = Mock()
        good.json.return_value = {"official": "fixture"}
        with patch.object(collection.requests, "get", side_effect=[requests.Timeout(), good]) as get, \
                patch.object(collection, "sleep") as sleep:
            self.assertEqual(collection.download_json("https://example.org/fixture"), {"official": "fixture"})
        self.assertEqual(get.call_count, 2)
        self.assertEqual(get.call_args.kwargs["timeout"], (8, 30))
        sleep.assert_called_once_with(1)

    def test_network_failure_stops_after_three_attempts(self):
        with patch.object(collection.requests, "get", side_effect=requests.ConnectionError("offline")) as get, \
                patch.object(collection, "sleep"):
            with self.assertRaisesRegex(requests.ConnectionError, "offline"):
                collection.download_text("https://example.org/fixture")
        self.assertEqual(get.call_count, 3)

    def test_permanent_http_error_is_not_retried(self):
        response = requests.Response()
        response.status_code = 404
        with patch.object(collection.requests, "get", return_value=response) as get, patch.object(collection, "sleep"):
            with self.assertRaises(requests.HTTPError):
                collection.download_json("https://example.org/missing")
        self.assertEqual(get.call_count, 1)


class UpdateTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.archive = self.root / "archive.sqlite3"
        self.base = self.root / "base"
        self.base.mkdir()
        (self.base / "sample.csv").write_text("previous")

    def run_update(self, worker, *, offline=False):
        return update(root=self.root, archive=self.archive, base_data=self.base, worker=worker, offline=offline)

    def valid_worker(self, stage, previous, offline, reuse, log):
        self.assertTrue((previous / "sample.csv").is_file())
        (stage / "data" / "sample.csv").write_text("validated" if not offline else "offline only")
        (stage / "worker.json").write_text(json.dumps({
            "steps": [{"step": "validate", "status": "ok"}], "forecast_exports_reused": False
        }))
        log.write_text("simulated successful worker")

    def test_full_update_publishes_only_complete_snapshot_and_persists_status(self):
        with patch.object(project_update, "commit_archive", return_value={"cpi": {"new_forecasts": 0}}):
            summary = self.run_update(self.valid_worker)
        self.assertEqual(summary["status"], "published")
        folder, updated = published_data(self.root, self.archive)
        self.assertEqual((folder / "sample.csv").read_text(), "validated")
        self.assertEqual((self.base / "sample.csv").read_text(), "previous")
        self.assertEqual(updated, summary["published_at_utc"])
        self.assertEqual(status(self.root, self.archive)["last_attempt"]["update_id"], summary["update_id"])

    def test_failed_build_preserves_the_last_publication(self):
        with patch.object(project_update, "commit_archive", return_value={}):
            initial = self.run_update(self.valid_worker)

        def interrupted(stage, previous, offline, reuse, log):
            (stage / "data" / "sample.csv").write_text("partial")
            raise requests.Timeout("simulated network failure")

        result = self.run_update(interrupted)
        self.assertEqual(result["status"], "failed")
        self.assertIn("simulated network failure", result["error"])
        folder, timestamp = published_data(self.root, self.archive)
        self.assertEqual((folder / "sample.csv").read_text(), "validated")
        self.assertEqual(timestamp, initial["published_at_utc"])

    def test_archive_failure_rolls_back_changes_and_publication(self):
        with patch.object(project_update, "commit_archive", return_value={}):
            first = self.run_update(self.valid_worker)

        def partially_apply(folder, db, reused):
            db.execute("INSERT INTO forecast_snapshots VALUES ('test', '{}')")
            raise ValueError("simulated archive failure")

        with patch.object(project_update, "commit_archive", side_effect=partially_apply):
            failed = self.run_update(self.valid_worker)
        self.assertEqual(failed["status"], "failed")
        with connect(self.archive) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM forecast_snapshots").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM update_publications").fetchone()[0], 1)
        self.assertEqual(published_data(self.root, self.archive)[1], first["published_at_utc"])

    def test_offline_check_preserves_archive_and_never_publishes(self):
        with patch.object(project_update, "commit_archive") as commit:
            report = self.run_update(self.valid_worker, offline=True)
        commit.assert_not_called()
        self.assertEqual(report["status"], "verified_offline")
        self.assertFalse(self.archive.exists())
        self.assertEqual(published_data(self.root, self.archive), (None, None))

    def test_concurrent_update_fails_without_touching_the_running_status(self):
        with update_lock(self.root):
            with self.assertRaisesRegex(RuntimeError, "already running"):
                self.run_update(self.valid_worker)
        self.assertFalse((self.root / "last_attempt.json").exists())

    def test_backup_restore_is_checked_and_never_overwrites(self):
        with connect(self.archive, writable=True) as db, db:
            db.execute("INSERT INTO forecast_snapshots VALUES ('saved', '{}')")
        backup = copy_archive(self.archive, self.root / "backup.sqlite3")
        restored = copy_archive(backup, self.root / "restored.sqlite3")
        with self.assertRaises(FileExistsError):
            copy_archive(backup, restored)
        with connect(restored) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(db.execute("SELECT snapshot_id FROM forecast_snapshots").fetchone()[0], "saved")

    def test_forecast_reuse_requires_exact_archived_exports(self):
        with connect(self.archive, writable=True) as db:
            for indicator, spec in SPECS.items():
                path = self.base / f"{spec.file_prefix}_forecasts.csv"
                path.write_text("same-origin synthetic fixture")
                predictions = [{
                    "point": {
                        "indicator": indicator, "origin_date": "2025-01-20", "target_month": target,
                        "horizon_months": horizon, "model": model, "model_version": "fixture",
                        "forecast_pct": 1, "selected_on_validation": 0,
                        "latest_observation_month": "2024-12", "latest_observation_pct": 1,
                    },
                    "intervals": [],
                } for model in MODEL_NAMES for horizon, target in ((1, "2025-02"), (3, "2025-04"),
                                                                    (6, "2025-07"), (12, "2026-01"))]
                archive_predictions(db, "test-snapshot", {}, predictions, generation_at=None,
                                    provenance="legacy_import", point_hash=sha256(path.read_bytes()).hexdigest(),
                                    metadata_hash="test", now="2025-01-20T18:00:00+00:00")
        self.assertTrue(archived_exports(self.base, self.archive))
        path.write_text("changed export")
        self.assertFalse(archived_exports(self.base, self.archive))

    def test_dashboard_shows_verified_publication_time_in_masthead(self):
        with patch("src.project_update.published_data", return_value=(None, "2026-12-20T19:45:00+00:00")):
            app = AppTest.from_file(str(PROJECT_ROOT / "app.py"), default_timeout=15).run()
        self.assertFalse(app.exception)
        self.assertTrue(any("Updated 20 Dec 2026, 19:45 GMT" in element.proto.body
                            for element in app.get("html")))


class SourceChecks(unittest.TestCase):
    def test_source_data_unchanged_revised_and_regressed(self):
        indicator = INDICATORS["cpi"]
        column = indicator.headline.column
        dates = pd.to_datetime(["2026-10-01", "2026-11-01"])
        old = pd.DataFrame({"date": dates, column: [3.6, 3.6]})
        metadata = {
            "retrieved_at_utc": "2026-12-20T14:23:34+00:00",
            "latest_observation_period": "2026-11",
            "advertised_latest_period": "2026-11",
            "release_date": "2026-12-16",
            "next_scheduled_release_date": "2027-01-20",
        }
        with patch.object(update_worker, "INDICATORS", {"cpi": indicator}):
            for frame, expected in [(old, "unchanged"), (old.assign(**{column: [3.5, 3.6]}), "historical_values_changed"),
                                    (old.iloc[:1], "observations_missing")]:
                with self.subTest(expected=expected), patch.object(update_worker, "read_source",
                                                                   side_effect=[(frame, metadata), (old, metadata)]):
                    report = update_worker.source_report(Path("previous"), date(2026, 12, 20))["cpi"]
                    self.assertEqual(report["change"], expected)

    def test_release_day_and_stale_next_day_stay_distinct(self):
        metadata = {"retrieved_at_utc": "2026-12-20T14:23:34+00:00", "latest_observation_period": "2026-11",
                    "release_date": "2026-12-16", "next_scheduled_release_date": "2027-01-20"}
        self.assertEqual(update_worker.freshness_status("cpi", metadata, date(2027, 1, 20)), "release_due_today")
        self.assertEqual(update_worker.freshness_status("cpi", metadata, date(2027, 1, 21)), "stale")


if __name__ == "__main__":
    unittest.main()
