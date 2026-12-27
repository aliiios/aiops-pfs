
"""Unit tests for the ETL command-line entry point."""

import unittest

from unittest.mock import Mock, patch

import psycopg

from data.etl.main import main, parse_args
from data.etl.pipeline import BatchResult
from data.etl.prometheus_client import PrometheusError


class TestMain(unittest.TestCase):

    def setUp(self):
        self.result = BatchResult(
            checkpoint_before=120,
            checkpoint_after=180,
            start=180,
            end=180,
            latest_closed=180,
            extracted_rows=4,
            affected_rows=4,
            quality_counts={"valid": 4},
            remaining_windows=0,
            inserted_rows=4,
        )

    def test_default_arguments(self):
        args = parse_args([])

        self.assertFalse(args.once)
        self.assertEqual(args.interval, 60)
        self.assertEqual(args.bootstrap_windows, 5)
        self.assertEqual(args.max_batch_windows, 60)

    def test_once_argument(self):
        args = parse_args(["--once"])

        self.assertTrue(args.once)

    def test_invalid_interval(self):
        with self.assertRaises(SystemExit):
            parse_args(["--interval", "0"])

    @patch("data.etl.main.load_catalog")
    @patch("data.etl.main.run_cycle")
    def test_once_success(self, cycle, catalog):
        cycle.return_value = self.result

        with self.assertLogs(level="INFO"):
            code = main(["--once"])

        self.assertEqual(code, 0)
        cycle.assert_called_once()

    @patch("data.etl.main.load_catalog")
    @patch("data.etl.main.run_cycle")
    def test_once_prometheus_failure(self, cycle, catalog):
        cycle.side_effect = PrometheusError(
            "Prometheus unavailable at https://user:secret@example.invalid"
        )

        with self.assertLogs(level="ERROR") as captured:
            code = main(["--once"])

        self.assertEqual(code, 1)
        cycle.assert_called_once()
        self.assertNotIn("secret", "\n".join(captured.output))

    @patch("data.etl.main.load_catalog")
    @patch("data.etl.main.run_cycle")
    def test_once_database_failure(self, cycle, catalog):
        cycle.side_effect = psycopg.OperationalError(
            "Database unavailable"
        )

        with self.assertLogs(level="ERROR"):
            code = main(["--once"])

        self.assertEqual(code, 1)

    @patch("data.etl.main.wall_time")
    @patch("data.etl.main.load_catalog")
    @patch("data.etl.main.run_cycle")
    def test_aligned_continuous_mode(
        self, cycle, catalog, clock
    ):
        cycle.return_value = self.result

        clock.side_effect = [138, 140]

        stop = Mock()
        stop.is_set.side_effect = [False, True]

        with self.assertLogs(level="INFO"):
            code = main(
                ["--interval", "60",
                 "--align-second", "18",
                 "--metrics-port", "0"],
                stop_event=stop,
            )

        self.assertEqual(code, 0)
        cycle.assert_called_once()
        stop.wait.assert_called_once_with(58)


    @patch("data.etl.main.load_catalog")
    @patch("data.etl.main.run_cycle")
    def test_continuous_mode(self, cycle, catalog):
        cycle.return_value = self.result

        stop = Mock()
        stop.is_set.side_effect = [False, True]

        with self.assertLogs(level="INFO"):
            code = main(
                ["--interval", "60", "--metrics-port", "0"],
                stop_event=stop,
            )

        self.assertEqual(code, 0)
        cycle.assert_called_once()
        stop.wait.assert_called_once_with(60)

    @patch("data.etl.main.load_catalog")
    @patch("data.etl.main.run_cycle")
    def test_retry_after_failure(self, cycle, catalog):
        cycle.side_effect = [
            PrometheusError("Unavailable"),
            self.result,
        ]

        stop = Mock()
        stop.is_set.side_effect = [
            False, False, True
        ]

        with self.assertLogs(level="INFO"):
            code = main(
                ["--interval", "10", "--metrics-port", "0"],
                stop_event=stop,
            )

        self.assertEqual(code, 0)
        self.assertEqual(cycle.call_count, 2)
        self.assertEqual(stop.wait.call_count, 2)


if __name__ == "__main__":
    unittest.main()
