from contextlib import redirect_stdout
from io import StringIO
import unittest
from unittest.mock import Mock, patch

import run_all


class RunAllTests(unittest.TestCase):
    def test_failures_do_not_stop_independent_pipelines(self):
        failure = Mock(return_value=1)
        crash = Mock(side_effect=ValueError("bad data"))
        success = Mock()
        success.return_value = None
        report = StringIO()
        with redirect_stdout(report):
            result = run_all.run_pipelines([("one", failure), ("two", crash), ("three", success)])
        self.assertEqual(result, 1)
        success.assert_called_once_with()
        self.assertIn("FAILED  one", report.getvalue())
        self.assertIn("FAILED  two", report.getvalue())
        self.assertIn("OK  three", report.getvalue())

    def test_failed_cpi_download_skips_its_analysis(self):
        with patch.object(run_all.inflation, "main", return_value=1), patch.object(run_all.analysis, "main") as analyse:
            self.assertEqual(run_all.run_inflation(), 1)
        analyse.assert_not_called()
