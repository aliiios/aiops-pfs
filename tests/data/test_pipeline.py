
"""Unit tests for the ETL pipeline."""

import unittest

from datetime import datetime, timezone
from unittest.mock import Mock, patch

from data.etl.catalog import load_catalog
from data.etl.pipeline import run_once
from data.etl.repository import BatchWriteStats
from data.etl.prometheus_client import PrometheusError


class TestPipeline(unittest.TestCase):

    def setUp(self):
        self.catalog = load_catalog()

        self.client = Mock()
        self.repository = Mock()

        self.repository.save_batch_with_stats.return_value = BatchWriteStats(
            inserted_rows=20,
            affected_rows=20,
        )

        self.now = datetime(
            2026, 12, 20, 4, 30, 30,
            tzinfo=timezone.utc,
        )

        self.latest = int(
            datetime(
                2026, 12, 20, 4, 30,
                tzinfo=timezone.utc,
            ).timestamp()
        )

        self.rows = [
            {"quality": "valid"}
            for _ in range(15)
        ] + [
            {"quality": "partial"}
            for _ in range(5)
        ]

    def run_pipeline(self, **kwargs):
        return run_once(
            self.client,
            self.catalog,
            self.repository,
            now=self.now,
            **kwargs,
        )

    @patch("data.etl.pipeline.extract_feature_batch")
    def test_bootstrap(self, extract):
        self.repository.get_checkpoint.return_value = None
        extract.return_value = self.rows

        result = self.run_pipeline()

        self.assertIsNone(result.checkpoint_before)
        self.assertEqual(result.start, self.latest - 240)
        self.assertEqual(result.end, self.latest)
        self.assertEqual(result.checkpoint_after, self.latest)
        self.assertEqual(result.extracted_rows, 20)
        self.assertEqual(result.affected_rows, 20)
        self.assertEqual(result.inserted_rows, 20)
        self.assertEqual(result.remaining_windows, 0)

        self.assertEqual(
            result.quality_counts,
            {"valid": 15, "partial": 5},
        )

        extract.assert_called_once_with(
            self.client,
            self.catalog,
            self.latest - 240,
            self.latest,
        )

        self.repository.save_batch_with_stats.assert_called_once_with(
            self.rows,
            source="prometheus",
            expected_previous=None,
            start=self.latest - 240,
            end=self.latest,
            target_ids={
                "s1.host",
                "s2.host",
                "s3.host",
                "s3.lab-api",
            },
        )

    @patch("data.etl.pipeline.extract_feature_batch")
    def test_resume_from_checkpoint(self, extract):
        previous = self.latest - 180

        self.repository.get_checkpoint.return_value = previous
        extract.return_value = self.rows

        result = self.run_pipeline()

        self.assertEqual(result.checkpoint_before, previous)
        self.assertEqual(result.start, previous + 60)
        self.assertEqual(result.end, self.latest)

        self.repository.save_batch_with_stats.assert_called_once()

    @patch("data.etl.pipeline.extract_feature_batch")
    def test_bounded_batch(self, extract):
        previous = self.latest - 200 * 60

        self.repository.get_checkpoint.return_value = previous
        extract.return_value = self.rows

        result = self.run_pipeline()

        self.assertEqual(result.start, previous + 60)
        self.assertEqual(result.end, previous + 60 * 60)
        self.assertEqual(result.remaining_windows, 140)

    @patch("data.etl.pipeline.extract_feature_batch")
    def test_no_new_windows(self, extract):
        self.repository.get_checkpoint.return_value = self.latest

        result = self.run_pipeline()

        self.assertEqual(result.extracted_rows, 0)
        self.assertEqual(result.affected_rows, 0)
        self.assertEqual(result.checkpoint_after, self.latest)

        extract.assert_not_called()
        self.repository.save_batch_with_stats.assert_not_called()

    @patch("data.etl.pipeline.extract_feature_batch")
    def test_prometheus_failure(self, extract):
        self.repository.get_checkpoint.return_value = None
        extract.side_effect = PrometheusError("Unavailable")

        with self.assertRaises(PrometheusError):
            self.run_pipeline()

        self.repository.save_batch_with_stats.assert_not_called()

    @patch("data.etl.pipeline.extract_feature_batch")
    def test_database_failure(self, extract):
        self.repository.get_checkpoint.return_value = None
        extract.return_value = self.rows

        self.repository.save_batch_with_stats.side_effect = RuntimeError(
            "Database unavailable"
        )

        with self.assertRaises(RuntimeError):
            self.run_pipeline()

    def test_invalid_batch_size(self):
        with self.assertRaises(ValueError):
            self.run_pipeline(max_batch_windows=61)

    def test_invalid_bootstrap_size(self):
        with self.assertRaises(ValueError):
            self.run_pipeline(bootstrap_windows=0)


if __name__ == "__main__":
    unittest.main()
