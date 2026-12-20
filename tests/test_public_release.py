"""Release regressions and an offline, SQLite-free public checkout smoke test."""

from contextlib import redirect_stdout
from datetime import date, datetime, timezone
import io
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd

from src import forecast_engine, main, update_worker
from src.config import PROJECT_ROOT
from src.forecast_data import read_inputs
from src.forecast_view_data import read_snapshot, snapshot_paths
from src.observations import ONS_DEFINITIONS, prepare_ons_series
from src.project_update import update
from src.snapshot_manifest import verify_manifest


BUNDLE = PROJECT_ROOT / "public_data"


class ReleaseRegressionTests(unittest.TestCase):
    def test_cpi_main_rejects_wrong_identity_and_truncated_history(self):
        months = pd.date_range(end="2026-11-01", periods=300, freq="MS")
        title, unit, _, _ = ONS_DEFINITIONS["D7G7"]
        payload = {
            "description": dict(cdid="OTHER", datasetId="MM23", title=title, unit=unit, date="2026 NOV"),
            "months": [dict(date=month.strftime("%Y %b"), value="2") for month in months],
        }
        for identity in ("OTHER", "D7G7"):
            payload["description"]["cdid"] = identity
            with self.subTest(identity=identity), patch.object(main, "download_inflation_data", return_value=payload), \
                    patch.object(main, "save_data") as save, redirect_stdout(io.StringIO()):
                self.assertEqual(main.main(), 1)
                save.assert_not_called()

    def test_provider_unit_is_checked_independently_from_identity(self):
        title, _, _, _ = ONS_DEFINITIONS["D7G7"]
        payload = {"description": dict(cdid="D7G7", datasetId="MM23", title=title,
                                        unit="Index, base year = 100", date="1989 JAN"),
                   "months": [{"date": "1989 JAN", "value": "5.0"}]}
        with self.assertRaisesRegex(ValueError, "title or unit"):
            prepare_ons_series(payload, main.CPI, datetime.now(timezone.utc))

    def test_point_metrics_and_fixed_coverage_must_match_backtest(self):
        original = snapshot_paths("cpi", BUNDLE)
        for metric in ("mae_pp", "rmse_pp", "mean_forecast_error_pp", "n_forecasts", "pi95_coverage_pct"):
            with self.subTest(metric=metric), TemporaryDirectory() as directory:
                paths = {**original, "performance": Path(directory) / "performance.csv"}
                table = pd.read_csv(original["performance"])
                row = table.index[table["phase"].eq("final")][0]
                table.loc[row, metric] += 1
                table.to_csv(paths["performance"], index=False)
                with self.assertRaises(ValueError):
                    read_snapshot("cpi", paths)

    def test_interval_score_must_match_bounds_and_outcome(self):
        paths = snapshot_paths("cpi", BUNDLE)
        with TemporaryDirectory() as directory:
            replay = pd.read_csv(paths["replay"])
            replay.loc[0, "interval_score_pp"] += 1
            paths["replay"] = Path(directory) / "replay.csv"
            replay.to_csv(paths["replay"], index=False)
            with self.assertRaisesRegex(ValueError, "scores disagree"):
                read_snapshot("cpi", paths)

    def test_december_10_does_not_treat_later_releases_as_known(self):
        dataset, metadata = read_inputs(BUNDLE / "uk_macro_monthly_analysis.csv", BUNDLE / "uk_macro_monthly_metadata.json")
        with patch.object(update_worker, "read_inputs", return_value=(dataset, metadata)), TemporaryDirectory() as folder:
            destination = Path(folder)
            with patch.object(update_worker, "DATA_FOLDER", destination):
                status, reused = update_worker.prepare_forecasts(
                    BUNDLE, date(2026, 12, 10), False, False, lambda _name, run: run()
                )
            self.assertEqual(status, "unavailable")
            self.assertFalse(reused)
            self.assertTrue((destination / "forecast_status.json").is_file())
            self.assertFalse((destination / "uk_inflation_forecasts.csv").exists())
        with patch.object(update_worker, "read_inputs", return_value=(dataset, metadata)):
            readiness = update_worker.forecast_readiness(date(2026, 12, 10))
        self.assertEqual(readiness["cpi"]["latest_eligible_month"], "2026-10")
        self.assertEqual(readiness["gdp"]["latest_eligible_month"], "2026-09")

    def test_pending_releases_preserve_older_point_and_history_exports(self):
        dataset, metadata = read_inputs(BUNDLE / "uk_macro_monthly_analysis.csv", BUNDLE / "uk_macro_monthly_metadata.json")
        with TemporaryDirectory() as folder:
            root = Path(folder)
            destination = root / "data"
            destination.mkdir()
            (root / "reports").mkdir()
            with patch.object(update_worker, "read_inputs", return_value=(dataset, metadata)), \
                    patch.object(update_worker, "DATA_FOLDER", destination), patch.object(update_worker, "OUTPUT_ROOT", root):
                status, _ = update_worker.prepare_forecasts(
                    BUNDLE, date(2027, 1, 5), False, False, lambda _name, run: run()
                )
            self.assertEqual(status, "older_forecast")
            for prefix in ("uk_inflation", "uk_gdp"):
                name = f"{prefix}_forecast_metadata.json"
                self.assertEqual((destination / name).read_bytes(), (BUNDLE / name).read_bytes())
            self.assertEqual(read_snapshot("cpi", snapshot_paths("cpi", destination)).origin,
                             pd.Timestamp("2026-12-20"))

    def test_pending_forecast_status_does_not_block_indicator_publication(self):
        import json
        from src.project_update import published_data

        def worker(stage, previous, offline, reuse, log):
            (stage / "data" / "validated_indicators.csv").write_text("month,value\n2026-12,1\n")
            (stage / "worker.json").write_text(json.dumps({"forecast_status": "unavailable"}))
        with TemporaryDirectory() as folder:
            root = Path(folder)
            with patch("src.project_update.capture_exports") as capture, \
                    patch("src.project_update.sync_indicator", return_value=(0, 0)) as sync:
                result = update(root=root, archive=root / "archive.sqlite3", worker=worker)
            self.assertEqual(result["status"], "published")
            capture.assert_not_called()
            self.assertEqual(sync.call_count, 2)
            path, _ = published_data(root, root / "archive.sqlite3")
            self.assertTrue((path / "validated_indicators.csv").is_file())

    def test_manifest_rejects_changed_exports(self):
        with TemporaryDirectory() as folder:
            staged = Path(folder) / "public_data"
            shutil.copytree(BUNDLE, staged)
            with (staged / "forecast_outcomes.csv").open("a") as destination:
                destination.write("\n")
            with self.assertRaisesRegex(ValueError, "file manifest"):
                verify_manifest(staged, "public")

    def test_reuse_rejects_obsolete_model_version_despite_identical_inputs(self):
        import json
        from src import economic_analysis

        with TemporaryDirectory() as folder:
            root = Path(folder)
            previous, destination = root / "previous", root / "next"
            shutil.copytree(BUNDLE, previous)
            destination.mkdir()
            (root / "reports").mkdir()
            for name in ("uk_macro_monthly_analysis.csv", "uk_macro_monthly_metadata.json"):
                shutil.copyfile(previous / name, destination / name)
            for indicator in ("inflation", "gdp"):
                path = previous / f"uk_{indicator}_forecast_metadata.json"
                metadata = json.loads(path.read_text())
                metadata.update(model_version=forecast_engine.MODEL_VERSION, forecast_run_mode="forward",
                                forecast_versions=forecast_engine.FORECAST_VERSIONS)
                path.write_text(json.dumps(metadata))
            with patch.object(update_worker, "OUTPUT_ROOT", root), patch.object(update_worker, "DATA_FOLDER", destination), \
                    patch.object(economic_analysis, "DATASET_PATH", destination / "uk_macro_monthly_analysis.csv"), \
                    patch.object(economic_analysis, "METADATA_PATH", destination / "uk_macro_monthly_metadata.json"):
                self.assertTrue(update_worker.reuse_same_origin(previous, date(2026, 12, 20)))
                metadata["model_version"] = "obsolete-fixture"
                path.write_text(json.dumps(metadata))
                self.assertFalse(update_worker.reuse_same_origin(previous, date(2026, 12, 20)))

    def test_clean_directory_renders_every_public_section_without_network_or_archive(self):
        with TemporaryDirectory() as folder:
            checkout = Path(folder)
            for name in ("app.py", "public_app.py", "requirements.txt"):
                shutil.copyfile(PROJECT_ROOT / name, checkout / name)
            for name in ("src", ".streamlit", "public_data"):
                shutil.copytree(PROJECT_ROOT / name, checkout / name,
                                ignore=shutil.ignore_patterns("__pycache__", "secrets.toml"))
            script = """
from importlib import import_module
from unittest.mock import patch
from streamlit.testing.v1 import AppTest

guards = (
    patch("socket.socket.connect", side_effect=AssertionError("network")),
    patch("sqlite3.connect", side_effect=AssertionError("SQLite")),
    patch("src.forecast_engine.run", side_effect=AssertionError("forecast execution")),
    patch("src.forecast_uncertainty.main", side_effect=AssertionError("calibration execution")),
    patch("src.project_update.published_data", side_effect=AssertionError("local publication")),
)
with guards[0], guards[1], guards[2], guards[3], guards[4]:
    app = AppTest.from_file("public_app.py").run()
    for section, minimum in (("Overview", 2), ("Economic indicators", 1), ("Analysis", 4),
                             ("Data and methodology", 0), ("Forecasts", 2)):
        app.radio[0].set_value(section).run()
        assert not app.exception and not app.error, (section, list(app.exception), list(app.error))
        assert all("scheduled release or decision is due" in warning.value for warning in app.warning), section
        assert len(app.get("plotly_chart")) >= minimum, section
    app.selectbox(key="forecast-indicator").set_value("gdp").run()
    assert not app.exception and not app.error
    assert any("1 pending" in item.value for item in app.markdown)
    print("All five public dashboard sections rendered, including CPI and GDP forecasts.")
"""
            completed = subprocess.run([sys.executable, "-B", "-c", script], cwd=checkout,
                                       capture_output=True, text=True, timeout=60)
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            self.assertIn("All five public dashboard sections rendered", completed.stdout)


if __name__ == "__main__":
    unittest.main()
