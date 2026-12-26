
"""Tests for experimental run metadata parsing."""

import json
import tempfile
import unittest

from pathlib import Path
from uuid import uuid4

from data.datasets.run_importer import (
    UNKNOWN_CONFIG_HASH,
    parse_run_directory,
    scan_runs,
)


class TestRunImporter(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

        self.run_id = str(uuid4())
        self.run_dir = self.root / self.run_id
        self.run_dir.mkdir()

        self.started = {
            "run_id": self.run_id,
            "target_id": "s3.lab-api",
            "scenario": "healthy_variable",
            "start_utc": "2026-12-20T18:00:00Z",
            "status": "running",
            "config_hash": "a" * 64,
        }

        self.finished = {
            "run_id": self.run_id,
            "end_utc": "2026-12-20T19:00:00Z",
            "duration_s": 3600,
            "status": "completed",
            "exit_code": 0,
        }

    def tearDown(self):
        self.temp.cleanup()

    def write_started(self):
        path = self.run_dir / "run.started.ndjson"

        path.write_text(
            json.dumps(self.started) + "\n",
            encoding="utf-8",
        )

    def write_finished(self):
        path = self.run_dir / "run.finished.ndjson"

        path.write_text(
            json.dumps(self.finished) + "\n",
            encoding="utf-8",
        )

    def test_running_run(self):
        self.write_started()

        run = parse_run_directory(self.run_dir)

        self.assertEqual(run.status, "running")
        self.assertIsNone(run.end_utc)
        self.assertEqual(run.target_id, "s3.lab-api")

    def test_completed_run(self):
        self.write_started()
        self.write_finished()

        run = parse_run_directory(self.run_dir)

        self.assertEqual(run.status, "done")
        self.assertIsNotNone(run.end_utc)
        self.assertEqual(run.config_hash, "a" * 64)

    def test_aborted_run(self):
        self.finished["status"] = "failed_or_interrupted"
        self.finished["exit_code"] = 130

        self.write_started()
        self.write_finished()

        run = parse_run_directory(self.run_dir)

        self.assertEqual(run.status, "aborted")

    def test_aborted_run_with_unknown_exit_code(self):
        self.finished["status"] = "failed_or_interrupted"
        self.finished["exit_code"] = None

        self.write_started()
        self.write_finished()

        run = parse_run_directory(self.run_dir)

        self.assertEqual(run.status, "aborted")
        self.assertIsNotNone(run.end_utc)

    def test_completed_run_with_unknown_exit_code_rejected(self):
        self.finished["exit_code"] = None

        self.write_started()
        self.write_finished()

        with self.assertRaises(ValueError):
            parse_run_directory(self.run_dir)

    def test_missing_config_hash(self):
        del self.started["config_hash"]

        self.write_started()

        run = parse_run_directory(self.run_dir)

        self.assertEqual(
            run.config_hash,
            UNKNOWN_CONFIG_HASH,
        )

    def test_invalid_config_hash(self):
        self.started["config_hash"] = "invalid"

        self.write_started()

        with self.assertRaises(ValueError):
            parse_run_directory(self.run_dir)

    def test_non_utc_timestamp(self):
        self.started["start_utc"] = (
            "2026-12-20T18:00:00+01:00"
        )

        self.write_started()

        with self.assertRaises(ValueError):
            parse_run_directory(self.run_dir)

    def test_mismatched_run_id(self):
        self.finished["run_id"] = str(uuid4())

        self.write_started()
        self.write_finished()

        with self.assertRaises(ValueError):
            parse_run_directory(self.run_dir)

    def test_invalid_duration(self):
        self.finished["duration_s"] = 30

        self.write_started()
        self.write_finished()

        with self.assertRaises(ValueError):
            parse_run_directory(self.run_dir)

    def test_completed_run_with_nonzero_exit_code(self):
        self.finished["exit_code"] = 1

        self.write_started()
        self.write_finished()

        with self.assertRaises(ValueError):
            parse_run_directory(self.run_dir)

    def test_nanosecond_timestamp(self):
        self.started["start_utc"] = (
            "2026-12-19T21:54:47.819302Z"
        )

        self.finished["end_utc"] = (
            "2026-12-20T03:54:48.267792518Z"
        )

        self.finished["duration_s"] = 21600

        self.write_started()
        self.write_finished()

        run = parse_run_directory(self.run_dir)

        self.assertEqual(run.status, "done")
        self.assertEqual(
            run.end_utc.microsecond,
            267792,
        )

    def test_scan_runs(self):
        self.write_started()
        self.write_finished()

        invalid_dir = self.root / str(uuid4())
        invalid_dir.mkdir()

        runs, errors = scan_runs(self.root)

        self.assertEqual(len(runs), 1)
        self.assertEqual(len(errors), 1)


if __name__ == "__main__":
    unittest.main()
