import json
import tempfile
import unittest

from pathlib import Path
from uuid import uuid4

from data.datasets.run_importer import (
    UNKNOWN_CONFIG_HASH,
    RunImportError,
    parse_run_directory,
    scan_runs,
)


class TestRunImporter(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)

        self.run_id = str(uuid4())
        self.run_dir = self.root / self.run_id

        self.run_dir.mkdir()

        self.started = {
            "run_id": self.run_id,
            "target_id": "s3.lab-api",
            "scenario": "healthy_variable",
            "start_utc": "2026-12-20T16:55:14Z",
            "status": "running",
        }

        self.finished = {
            "run_id": self.run_id,
            "end_utc": "2026-12-20T17:55:15Z",
            "duration_s": 3600,
            "status": "completed",
            "exit_code": 0,
        }

    def write_record(self, filename, record):
        path = self.run_dir / filename

        path.write_text(
            json.dumps(record) + "\n",
            encoding="utf-8",
        )

    def write_run(self, finished=True):
        self.write_record(
            "run.started.ndjson",
            self.started,
        )

        if finished:
            self.write_record(
                "run.finished.ndjson",
                self.finished,
            )

    def test_completed_run(self):
        self.write_run()

        run = parse_run_directory(self.run_dir)

        self.assertEqual(run.status, "done")
        self.assertEqual(run.run_id, self.run_id)
        self.assertEqual(run.target_id, "s3.lab-api")
        self.assertEqual(
            run.config_hash, UNKNOWN_CONFIG_HASH
        )
        self.assertIsNotNone(run.end_utc)

    def test_running_run(self):
        self.write_run(finished=False)

        run = parse_run_directory(self.run_dir)

        self.assertEqual(run.status, "running")
        self.assertIsNone(run.end_utc)

    def test_aborted_run(self):
        self.finished["status"] = (
            "failed_or_interrupted"
        )
        self.finished["exit_code"] = 1

        self.write_run()

        run = parse_run_directory(self.run_dir)

        self.assertEqual(run.status, "aborted")

    def test_mismatched_run_ids(self):
        self.finished["run_id"] = str(uuid4())

        self.write_run()

        with self.assertRaises(RunImportError):
            parse_run_directory(self.run_dir)

    def test_non_utc_timestamp(self):
        self.started["start_utc"] = (
            "2026-12-20T16:55:14"
        )

        self.write_run()

        with self.assertRaises(RunImportError):
            parse_run_directory(self.run_dir)

    def test_invalid_end_timestamp(self):
        self.finished["end_utc"] = (
            "2026-12-20T15:00:00Z"
        )

        self.write_run()

        with self.assertRaises(RunImportError):
            parse_run_directory(self.run_dir)

    def test_invalid_completion_exit_code(self):
        self.finished["exit_code"] = 1

        self.write_run()

        with self.assertRaises(RunImportError):
            parse_run_directory(self.run_dir)

    def test_invalid_duration(self):
        self.finished["duration_s"] = 10

        self.write_run()

        with self.assertRaises(RunImportError):
            parse_run_directory(self.run_dir)

    def test_known_config_hash(self):
        self.started["config_hash"] = "a" * 64

        self.write_run()

        run = parse_run_directory(self.run_dir)

        self.assertEqual(run.config_hash, "a" * 64)

    def test_invalid_config_hash(self):
        self.started["config_hash"] = "invalid"

        self.write_run()

        with self.assertRaises(RunImportError):
            parse_run_directory(self.run_dir)

    def test_scan_runs(self):
        self.write_run()

        (self.root / str(uuid4())).mkdir()

        runs, errors = scan_runs(self.root)

        self.assertEqual(len(runs), 1)
        self.assertEqual(len(errors), 1)


if __name__ == "__main__":
    unittest.main()
