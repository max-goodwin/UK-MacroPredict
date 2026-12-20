"""Check read-only forecast exports, chart semantics and dashboard controls."""

import json
import shutil
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

from src.config import PROJECT_ROOT
from src.economic_analysis import MEASURES
from src.forecast_engine import HORIZONS
from src.forecast_intervals import INTERVAL_LEVELS
from src.forecast_models import MODEL_NAMES
from src.forecast_uncertainty import EXPLORATORY, METHODS
from src.forecast_view import historical_figure, outlook_figure
from src.forecast_view_data import INDICATORS, pick_interval, read_snapshot, snapshot_paths


def make_exports(folder):
    """Small synthetic exports with distinct per-horizon selections and known coverage."""
    interval_rows, replay_rows, summary_rows = [], [], []
    current_origin = "2025-01-20"
    observed_month = "2024-11"
    release = "2025-01-10"
    for indicator, spec in INDICATORS.items():
        paths = snapshot_paths(indicator, folder)
        latest = 2.0 if indicator == "cpi" else 1.0
        point_rows, backtest_rows, performance = [], [], []
        selections = {}
        for horizon in HORIZONS:
            model_choice = "ridge" if indicator == "gdp" and horizon == 12 else "autoregression"
            selections[str(horizon)] = {"selected_model": model_choice}
            for model in MODEL_NAMES:
                keys = {"horizon_months": horizon, "model": model}
                selected = model == model_choice
                point = latest if model == "persistence" else latest + 0.2
                origin_keys = {
                    **keys, "origin_date": current_origin,
                    "target_month": str(pd.Period("2025-01", freq="M") + horizon),
                }
                point_rows.append({
                    **origin_keys, "selected_on_validation": selected, f"forecast_{spec.field}_pct": point,
                    f"latest_{spec.field}_reference_month": observed_month, f"latest_{spec.field}_pct": latest,
                })
                performance.append({
                    **keys, "phase": "final", "selected_on_validation": selected,
                    "n_forecasts": 3, "mae_pp": 0.1, "rmse_pp": 0.1,
                    "mean_forecast_error_pp": 0.1, "mae_improvement_vs_persistence_pct": 0.0,
                    "pi80_covered_count": 3, "pi95_covered_count": 3,
                    "pi80_coverage_pct": 100.0, "pi95_coverage_pct": 100.0,
                })
                archived = []
                for month in pd.period_range("2021-01", "2021-03", freq="M"):
                    saved = {
                        **keys, "origin_date": month.end_time.date().isoformat(),
                        "target_month": str(month + horizon),
                    }
                    backtest_rows.append({
                        **saved, "phase": "final", f"forecast_{spec.field}_pct": point,
                        f"actual_{spec.field}_pct": point - 0.1,
                        "pi80_lower_pct": point - 0.25, "pi80_upper_pct": point + 0.25,
                        "pi95_lower_pct": point - 0.5, "pi95_upper_pct": point + 0.5,
                    })
                    archived.append(saved)
                for method in METHODS:
                    for level in INTERVAL_LEVELS:
                        width = 0.5 if level == 80 else 1.0
                        interval = {
                            "indicator": indicator, "method": method, "nominal_level_pct": level,
                            "forecast_pct": point, "calibration_n": 24,
                            "latest_calibration_release": "2020-12-31",
                            "lower_pct": point - width / 2, "upper_pct": point + width / 2,
                        }
                        interval_rows.append({**origin_keys, **interval})
                        replay_rows.extend({
                            **saved, **interval, "analysis_scope": EXPLORATORY, "on_common_origin": True,
                            "economic_period": "pandemic",
                            "actual_pct": point - 0.1, "interval_width_pp": width,
                            "interval_score_pp": width, "covered": True,
                        } for saved in archived)
                        summary_rows.append({
                            **keys, "indicator": indicator, "method": method, "nominal_level_pct": level,
                            "economic_period": "all_final", "analysis_scope": EXPLORATORY,
                            "n_forecasts": 3, "coverage_pct": 100.0, "average_width_pp": width,
                            "mean_interval_score_pp": width,
                        })
        pd.DataFrame(point_rows).to_csv(paths["points"], index=False)
        pd.DataFrame(backtest_rows).to_csv(paths["backtest"], index=False)
        pd.DataFrame(performance).to_csv(paths["performance"], index=False)
        paths["metadata"].write_text(json.dumps({
            "origin_date": current_origin,
            "horizon_selections": selections,
            "confirmed_latest_releases": {indicator: {"reference_month": observed_month, "release_date": release}},
        }))
    pd.DataFrame(interval_rows).to_csv(paths["latest"], index=False)
    pd.DataFrame(replay_rows).to_csv(paths["replay"], index=False)
    pd.DataFrame(summary_rows).to_csv(paths["comparison"], index=False)
    pd.DataFrame({
        "reference_month": ["2024-10", observed_month], MEASURES["cpi"].column: [1.9, 2.0],
        MEASURES["gdp"].column: [0.9, 1.0],
    }).to_csv(paths["history"], index=False)


class SnapshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.folder = Path(directory.name)
        make_exports(cls.folder)
        cls.cpi = read_snapshot("cpi", snapshot_paths("cpi", cls.folder))
        cls.gdp = read_snapshot("gdp", snapshot_paths("gdp", cls.folder))

    def test_outlook_uses_the_saved_model_at_each_horizon(self):
        outlook = self.gdp.outlook(None, "expanding", 80)
        self.assertEqual(outlook["model"].tolist(), ["autoregression"] * 3 + ["ridge"])
        self.assertEqual(outlook["horizon_months"].tolist(), [1, 3, 6, 12])
        self.assertTrue(outlook["lower_pct"].lt(outlook["forecast_pct"]).all())
        self.assertTrue(outlook["upper_pct"].gt(outlook["forecast_pct"]).all())
        self.assertTrue(outlook["interval_method"].eq("expanding").all())
        self.assertEqual(self.gdp.model_at(12), "ridge")
        self.assertEqual(self.gdp.latest_month, "2024-11")
        self.assertEqual(self.gdp.latest_release, pd.Timestamp("2025-01-10"))

    def test_missing_single_interval_keeps_the_saved_point(self):
        subset = pick_interval(self.cpi.latest_intervals, "expanding", 95)
        missing = subset.index[subset["horizon_months"].eq(1) & subset["model"].eq("persistence")]
        partial = replace(self.cpi, latest_intervals=self.cpi.latest_intervals.drop(index=missing))
        first = partial.outlook("persistence", "expanding", 95).iloc[0]
        self.assertEqual(first["forecast_pct"], self.cpi.latest_value)
        self.assertTrue(pd.isna(first["lower_pct"]))

    def test_outlook_has_four_unconnected_forecast_points(self):
        outlook = self.cpi.outlook(None, "rolling_36m", 95)
        chart = outlook_figure(self.cpi, outlook, 6, 95, "Annual CPI inflation (%)")
        self.assertEqual(chart.data[0].mode, "lines")
        self.assertEqual(chart.data[1].mode, "markers")
        self.assertEqual(len(chart.data[1].x), 4)
        self.assertEqual(list(chart.data[1].marker.symbol).count("diamond"), 1)
        self.assertEqual(sum(shape.type == "rect" for shape in chart.layout.shapes), 4)

    def test_backtest_gaps_do_not_get_interpolated(self):
        points = self.cpi.backtest.query("horizon_months == 1 and model == 'persistence'").iloc[:3]
        replay = pick_interval(self.cpi.replay, "expanding", 80)
        chart = historical_figure(points.iloc[[0, 2]], replay, 80, "persistence", "CPI (%)")
        self.assertEqual(len(chart.data[-1].y), 3)
        self.assertTrue(pd.isna(chart.data[-1].y[1]))
        self.assertFalse(chart.data[-1].connectgaps)
        self.assertEqual(sum(trace.fill == "tonexty" for trace in chart.data), 2)

    def test_origin_mismatch_is_rejected(self):
        with TemporaryDirectory() as directory:
            paths = self.copy_exports(directory)
            metadata = paths["metadata"].read_text().replace(
                '"origin_date": "2025-01-20"', '"origin_date": "2000-01-01"', 1
            )
            paths["metadata"].write_text(metadata)
            with self.assertRaisesRegex(ValueError, "different origins"):
                read_snapshot("cpi", paths)

    def test_interval_for_a_different_point_forecast_is_rejected(self):
        with TemporaryDirectory() as directory:
            paths = self.copy_exports(directory)
            latest = pd.read_csv(paths["latest"])
            latest.loc[0, "forecast_pct"] += 0.01
            latest.to_csv(paths["latest"], index=False)
            with self.assertRaisesRegex(ValueError, "disagrees with the point forecast"):
                read_snapshot("cpi", paths)

    def test_interval_summary_cannot_disagree_with_replay(self):
        with TemporaryDirectory() as directory:
            paths = self.copy_exports(directory)
            summary = pd.read_csv(paths["comparison"])
            summary.loc[0, "coverage_pct"] -= 0.01
            summary.to_csv(paths["comparison"], index=False)
            with self.assertRaisesRegex(ValueError, "disagrees with the historical interval replay"):
                read_snapshot("cpi", paths)

    def test_missing_forecast_file_can_be_reported(self):
        with TemporaryDirectory() as directory:
            with self.assertRaises(FileNotFoundError):
                read_snapshot("cpi", snapshot_paths("cpi", Path(directory)))

    def copy_exports(self, directory):
        originals = snapshot_paths("cpi", self.folder)
        paths = snapshot_paths("cpi", Path(directory))
        for key in paths:
            shutil.copyfile(originals[key], paths[key])
        return paths


class ForecastDashboardTests(unittest.TestCase):
    def setUp(self):
        publication = patch("src.project_update.published_data", return_value=(None, None))
        publication.start()
        self.addCleanup(publication.stop)
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        folder = Path(directory.name)
        make_exports(folder)
        mock_paths = patch("src.forecast_view.snapshot_paths", side_effect=lambda name: snapshot_paths(name, folder))
        mock_paths.start()
        self.addCleanup(mock_paths.stop)
        archive = patch("src.forecast_track_view.ARCHIVE_PATH", folder / "forecast_archive.sqlite3")
        archive.start()
        self.addCleanup(archive.stop)

    def forecasts(self):
        app = AppTest.from_file(str(PROJECT_ROOT / "app.py"), default_timeout=15).run()
        return app.radio[0].set_value("Forecasts").run()

    def test_default_and_control_changes_show_expected_models_and_choices(self):
        app = self.forecasts()
        self.assertFalse(app.exception)
        self.assertFalse(app.error)
        self.assertEqual(app.selectbox(key="forecast-interval-method").value, "expanding")
        self.assertEqual(app.selectbox(key="forecast-model").value, "validation_selection")
        app.selectbox(key="forecast-indicator").set_value("gdp").run()
        app.selectbox(key="forecast-horizon").set_value(12).run()
        self.assertIn("Validation pick · Multivariate Ridge", app.selectbox(key="forecast-model").options)
        self.assertIn("Multivariate Ridge · 12-month horizon · 3 evaluated forecasts",
                      [caption.value for caption in app.caption])
        app.selectbox(key="forecast-model").set_value("historical_mean").run()
        app.selectbox(key="forecast-interval-method").set_value("rolling_60m").run()
        app.radio(key="forecast-level").set_value(95).run()
        self.assertFalse(app.exception)
        self.assertIn("Historical mean · 12-month horizon · 3 evaluated forecasts",
                      [caption.value for caption in app.caption])
        self.assertTrue(any("95% nominal" in text.value for text in app.markdown))
        self.assertEqual(len(app.get("plotly_chart")), 2)
        self.assertEqual(len(app.get("download_button")), 4)
        self.assertEqual([len(table.value) for table in app.dataframe], [4, 4])

    def test_missing_exports_show_recovery_instead_of_a_traceback(self):
        with patch("src.forecast_view.load_snapshot", side_effect=FileNotFoundError("missing export")):
            app = self.forecasts()
        self.assertFalse(app.exception)
        self.assertIn("missing export", app.error[0].value)
        self.assertTrue(any("Regenerate" in caption.value for caption in app.caption))


if __name__ == "__main__":
    unittest.main()
