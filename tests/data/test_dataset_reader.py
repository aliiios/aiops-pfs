import unittest

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock
from uuid import uuid4

from psycopg.pq import TransactionStatus

from data.datasets.dataset_reader import (
    METRIC_COLUMNS,
    DatasetReader,
    DatasetReadError,
    validate_bounds,
    normalize_utc,
    feature_from_row,
    run_from_row,
)


class TestDatasetReader(unittest.TestCase):

    def setUp(self):

        self.start = datetime(
            2026, 12, 20, 17, 0,
            tzinfo=timezone.utc,
        )

        self.end = self.start + timedelta(hours=1)

        self.feature = {
            "target_id": "s3.lab-api",
            "window_end": self.end,
            "cpu_pct": 12.5,
            "ram_pct": 18.3,
            "disk_pct": None,
            "net_rx_Bps": None,
            "net_tx_Bps": None,
            "net_err_ps": None,
            "uptime_s": None,
            "latency_ms": 45.2,
            "err_pct": 0.0,
            "availability": 1,
            "counts": {
                "cpu_pct": 4,
                "ram_pct": 4,
                "latency_ms": 4,
                "err_pct": 4,
                "availability": 4,
            },
            "quality": "valid",
            "schema_version": 1,
            "ingested_at": (
                self.end + timedelta(seconds=18)
            ),
        }

        self.run = {
            "run_id": uuid4(),
            "target_id": "s3.lab-api",
            "scenario": "healthy_variable",
            "start_utc": self.start,
            "end_utc": self.end,
            "expected_symptoms": [],
            "status": "done",
            "config_hash": "a" * 64,
        }

    def test_valid_bounds(self):

        validate_bounds(
            self.start,
            self.end,
        )

    def test_inverted_bounds(self):

        with self.assertRaises(DatasetReadError):

            validate_bounds(
                self.end,
                self.start,
            )

    def test_unaligned_bounds(self):

        with self.assertRaises(DatasetReadError):

            validate_bounds(
                self.start + timedelta(seconds=5),
                self.end,
            )

    def test_naive_timestamp_rejected(self):

        with self.assertRaises(DatasetReadError):

            normalize_utc(
                self.start.replace(tzinfo=None)
            )

    def test_normalize_utc(self):

        offset = timezone(
            timedelta(hours=2)
        )

        converted = normalize_utc(
            self.start.astimezone(offset)
        )

        self.assertEqual(
            converted.utcoffset(),
            timedelta(0),
        )

        self.assertEqual(converted, self.start)

    def test_feature_conversion(self):

        feature = feature_from_row(
            self.feature
        )

        self.assertEqual(
            feature.target_id, "s3.lab-api"
        )

        self.assertEqual(
            set(feature.metrics),
            set(METRIC_COLUMNS),
        )

        self.assertEqual(
            feature.metrics["cpu_pct"], 12.5
        )

        self.assertIsNone(
            feature.metrics["disk_pct"]
        )

        self.assertEqual(
            feature.metrics["err_pct"], 0.0
        )

    def test_feature_window_conversion(self):

        feature = feature_from_row(
            self.feature
        )

        window = feature.as_window()

        self.assertEqual(
            window.target_id, "s3.lab-api"
        )

        self.assertEqual(
            window.window_end, self.end
        )

        self.assertEqual(
            window.quality, "valid"
        )

    def test_unsupported_schema_version(self):

        self.feature["schema_version"] = 2

        with self.assertRaises(DatasetReadError):

            feature_from_row(
                self.feature
            )

    def test_run_conversion(self):

        run = run_from_row(self.run)

        self.assertEqual(
            run.run_id,
            str(self.run["run_id"]),
        )

        self.assertEqual(run.status, "done")
        self.assertEqual(run.start_utc, self.start)
        self.assertEqual(run.end_utc, self.end)

    def test_unfinished_run_preserved(self):

        self.run["status"] = "running"
        self.run["end_utc"] = None

        run = run_from_row(self.run)

        self.assertEqual(run.status, "running")
        self.assertIsNone(run.end_utc)

    def test_invalid_completed_run(self):

        self.run["end_utc"] = None

        with self.assertRaises(DatasetReadError):

            run_from_row(self.run)

    def test_read_snapshot(self):

        connection = MagicMock()

        connection.info.transaction_status = (
            TransactionStatus.IDLE
        )

        cursor = connection.cursor.return_value \
            .__enter__.return_value

        cursor.fetchone.return_value = {
            "captured_at": self.end,
        }

        cursor.fetchall.side_effect = [
            [{"target_id": "s3.lab-api"}],
            [self.feature],
            [self.run],
        ]

        reader = DatasetReader(connection)

        snapshot = reader.read_snapshot(
            self.start,
            self.end,
            ["s3.lab-api"],
        )

        self.assertEqual(
            len(snapshot.features), 1
        )

        self.assertEqual(
            len(snapshot.runs), 1
        )

        self.assertEqual(
            snapshot.target_ids,
            ("s3.lab-api",),
        )

        connection.transaction.assert_called_once()

        statements = [
            call.args[0]
            for call in cursor.execute.call_args_list
        ]

        self.assertTrue(
            any(
                "REPEATABLE READ READ ONLY" in sql
                for sql in statements
            )
        )

        self.assertFalse(
            any(
                "INSERT INTO" in sql.upper()
                or "UPDATE PUBLIC" in sql.upper()
                or "DELETE FROM" in sql.upper()
                for sql in statements
            )
        )

    def test_unknown_target(self):

        connection = MagicMock()

        connection.info.transaction_status = (
            TransactionStatus.IDLE
        )

        cursor = connection.cursor.return_value \
            .__enter__.return_value

        cursor.fetchone.return_value = {
            "captured_at": self.end,
        }

        cursor.fetchall.return_value = []

        reader = DatasetReader(connection)

        with self.assertRaises(DatasetReadError):

            reader.read_snapshot(
                self.start,
                self.end,
                ["unknown.target"],
            )

    def test_active_transaction_rejected(self):

        connection = MagicMock()

        connection.info.transaction_status = (
            TransactionStatus.INTRANS
        )

        reader = DatasetReader(connection)

        with self.assertRaises(DatasetReadError):

            reader.read_snapshot(
                self.start,
                self.end,
                ["s3.lab-api"],
            )


if __name__ == "__main__":
    unittest.main()
