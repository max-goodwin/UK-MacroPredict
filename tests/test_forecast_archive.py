"""Test SQLite persistence, release matching and real-world scoring with synthetic data."""

import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

from src.config import PROJECT_ROOT
from src.forecast_archive import archive_predictions, connect, outcome_history, record_outcomes, track_metrics, track_records
from src.archive_workflow import capture_exports, sync_indicator


PROVENANCE = {"cpi": {"series_id": "D7G7"}}
HASH = "synthetic-example"


def prediction(indicator="cpi", target="2025-02", forecast=2.5):
    return {
        "point": {
            "indicator": indicator, "origin_date": "2025-01-20", "target_month": target,
            "horizon_months": 1, "model": "autoregression", "model_version": "test-v1",
            "forecast_pct": forecast, "selected_on_validation": 1,
            "latest_observation_month": "2024-12", "latest_observation_pct": 1.5,
        },
        "intervals": [{"method": "fixed", "nominal_level_pct": 80,
                       "lower_pct": forecast - 0.5, "upper_pct": forecast + 0.5, "calibration_n": 30}],
    }


def insert(conn, data, *, stamp="2025-01-20T15:00:00+00:00", snapshot="example"):
    return archive_predictions(conn, snapshot, PROVENANCE, data, generation_at=None,
                               provenance="legacy_import", point_hash=HASH, metadata_hash=HASH, now=stamp)


def observe(conn, stamp, data, indicator="cpi"):
    return record_outcomes(conn, indicator, {"series_id": "D7G7", "retrieved_at_utc": stamp},
                           stamp, data, now=stamp)


def rows(conn, indicator="cpi", method="fixed", level=80):
    return track_records(conn, indicator, 1, "autoregression", method, level)


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "archive.sqlite3"

    def test_archive_persists_and_identical_reruns_are_idempotent(self):
        with connect(self.path, writable=True) as conn:
            self.assertEqual(insert(conn, [prediction()]), (1, 1))
        with connect(self.path, writable=True) as conn:
            self.assertEqual(insert(conn, [prediction()], stamp="2025-01-21T20:00:00+00:00"), (0, 0))
        with connect(self.path) as conn:
            saved = rows(conn)[0]
            self.assertIsNone(saved["generation_at_utc"])
            self.assertEqual(saved["archived_at_utc"], "2025-01-20T15:00:00.000000+00:00")
            self.assertEqual(saved["status"], "Pending")

    def test_overwrites_raise_and_transaction_remains_consistent(self):
        with connect(self.path, writable=True) as conn:
            insert(conn, [prediction()])
            with self.assertRaisesRegex(ValueError, "different values"):
                insert(conn, [prediction("gdp"), prediction(forecast=3)])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM forecasts").fetchone()[0], 1)
            with conn, self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute("UPDATE forecasts SET forecast_pct=0")
            with conn, self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute("DELETE FROM prediction_intervals")
            self.assertEqual(rows(conn)[0]["forecast_pct"], 2.5)

    def test_target_and_indicator_matching_preserve_first_value_and_revisions(self):
        with connect(self.path, writable=True) as conn:
            insert(conn, [prediction(), prediction("gdp")])
            self.assertEqual(observe(conn, "2025-03-20T08:00:00+00:00", {"2025-02": 2.0, "2025-01": 1.0}), (1, 0))
            self.assertEqual(observe(conn, "2025-04-20T08:00:00+00:00", {"2025-02": 2.0}), (0, 0))
            self.assertEqual(observe(conn, "2025-03-25T08:00:00+00:00", {"2025-02": 5.0}), (0, 0))
            self.assertEqual(observe(conn, "2025-05-20T08:00:00+00:00", {"2025-02": 3.0}), (0, 1))
            self.assertEqual(observe(conn, "2025-06-20T08:00:00+00:00", {"2025-02": 2.0}), (0, 1))
            self.assertEqual(observe(conn, "2025-06-20T08:00:00+00:00", {"2025-02": 2.0}), (0, 0))
            saved = rows(conn)[0]
            self.assertEqual((saved["first_observed_pct"], saved["latest_observed_pct"], saved["revisions"]), (2, 2, 2))
            self.assertEqual(saved["error_pp"], 0.5)
            self.assertEqual(rows(conn, "gdp")[0]["status"], "Pending")
            self.assertEqual([item["observation_kind"] for item in outcome_history(conn, "cpi")],
                             ["First observed", "Observed revision", "Observed revision"])

    def test_late_import_and_late_intervals_are_excluded_from_scores(self):
        with connect(self.path, writable=True) as conn:
            insert(conn, [prediction()])
            late = prediction()
            late["intervals"][0]["method"] = "expanding"
            self.assertEqual(insert(conn, [late], stamp="2025-02-02T08:00:00+00:00"), (0, 1))
            insert(conn, [prediction(forecast=3)], stamp="2025-02-02T08:00:00+00:00", snapshot="late")
            observe(conn, "2025-03-20T08:00:00+00:00", {"2025-02": 2.2})
            fixed = track_metrics(rows(conn))
            expanding = track_metrics(rows(conn, method="expanding"))
            self.assertEqual((fixed["n_forecasts"], fixed["n_intervals"]), (1, 1))
            self.assertEqual((expanding["n_forecasts"], expanding["n_intervals"]), (1, 0))
            self.assertIsNone(expanding["coverage_pct"])

    def test_rejects_outcome_before_reference_month_ended(self):
        with connect(self.path, writable=True) as conn:
            insert(conn, [prediction()])
            with self.assertRaisesRegex(ValueError, "before its target month ended"):
                observe(conn, "2025-02-25T08:00:00+00:00", {"2025-02": 2.0})
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM ons_snapshots").fetchone()[0], 0)

    def test_statistical_calculations_and_empty_sample(self):
        forecast_rows = [
            {"forward_verified": 1, "error_pp": -1, "interval_forward_verified": 1,
             "lower_pct": 1, "upper_pct": 2, "first_observed_pct": 2},
            {"forward_verified": 1, "error_pp": 3, "interval_forward_verified": 1,
             "lower_pct": 3, "upper_pct": 4, "first_observed_pct": 1},
            {"forward_verified": 1, "error_pp": None, "interval_forward_verified": 1},
            {"forward_verified": 0, "error_pp": 99, "interval_forward_verified": 0},
        ]
        metrics = track_metrics(forecast_rows)
        self.assertEqual(metrics["n_forecasts"], 2)
        self.assertEqual(metrics["mae_pp"], 2)
        self.assertAlmostEqual(metrics["rmse_pp"], 5 ** 0.5)
        self.assertEqual(metrics["bias_pp"], 1)
        self.assertEqual(metrics["coverage_pct"], 50)
        self.assertIsNone(track_metrics([])["mae_pp"])

    def test_backdated_export_is_never_captured_automatically(self):
        folder = self.path.parent
        (folder / "uk_inflation_forecasts.csv").write_text("not needed")
        (folder / "uk_inflation_forecast_metadata.json").write_text(
            '{"origin_date":"2020-01-01","forecast_run_mode":"retrospective"}'
        )
        self.assertEqual(capture_exports("cpi", path=self.path, folder=folder), (0, 0))
        self.assertFalse(self.path.exists())

    def test_gdp_outcome_is_growth_from_the_same_index_vintage(self):
        source = {
            "data_file": self.path.with_name("gdp.csv"), "freshness_file": self.path.with_name("gdp.json"),
            "value_column": "real_gdp_index", "series_id": "ECY2",
        }
        dates = pd.date_range("2024-02-01", "2025-02-01", freq="MS")
        pd.DataFrame({"date": dates, "real_gdp_index": [100] * 12 + [103]}).to_csv(source["data_file"], index=False)
        source["freshness_file"].write_text(json.dumps({
            "series_id": "ECY2", "status": "synthetic", "latest_observation_period": "2025-02",
            "latest_observation_date": "2025-02-01", "retrieved_at_utc": "2025-04-20T08:00:00+00:00",
            "release_date": "2025-04-15",
        }))
        with connect(self.path, writable=True) as conn:
            insert(conn, [prediction("gdp")])
        self.assertEqual(sync_indicator("gdp", path=self.path, source=source), (1, 0))
        with connect(self.path) as conn:
            self.assertAlmostEqual(rows(conn, "gdp")[0]["first_observed_pct"], 3)

    def test_dashboard_shows_pending_and_then_evaluated_record(self):
        with connect(self.path, writable=True) as conn:
            insert(conn, [prediction()])
        with patch("src.forecast_track_view.ARCHIVE_PATH", self.path):
            app = AppTest.from_string("""
import streamlit as st
from src.forecast_track_view import render
from src.forecast_view import download
render("cpi", 1, "autoregression", "fixed", 80, download)
""").run()
            self.assertFalse(app.exception)
            self.assertTrue(any("1 pending" in part.value for part in app.markdown))
            with connect(self.path, writable=True) as conn:
                observe(conn, "2025-03-20T08:00:00+00:00", {"2025-02": 2.0})
            app.run()
            self.assertFalse(app.exception)
            self.assertTrue(any("1 matched" in part.value for part in app.markdown))
            self.assertEqual(app.dataframe[0].value["MAE (pp)"][0], 0.5)
            self.assertTrue(app.get("plotly_chart"))


if __name__ == "__main__":
    unittest.main()
