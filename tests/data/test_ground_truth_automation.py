"""Offline tests for the private ground-truth transfer and import worker."""

import hashlib
import fcntl
import json
import os
import subprocess
import tempfile
import unittest

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import psycopg

from data.datasets import ground_truth_worker as worker
from data.datasets import sync_run_metadata as sender
from data.datasets.run_repository import RunWriteResult


class SenderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "runs"
        self.source.mkdir()
        (self.source / str(uuid4())).mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def test_destination_is_restricted(self):
        self.assertEqual(
            sender.validate_destination("m2sync@node-0:/srv/aiops/m2/ground-truth/incoming"),
            "m2sync@node-0:/srv/aiops/m2/ground-truth/incoming/",
        )
        for invalid in (
            "node-0:/tmp/../etc",
            "node-0:/tmp;touch-file",
            "node-0:relative/path",
            "node-0:/tmp$(id)",
            "node-0:/srv/aiops/m2/ground-truth",
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                sender.validate_destination(invalid)

    def test_success_marks_sync_complete_after_metadata_transfer(self):
        states = []
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            source = Path(command[-2])
            if source.is_file() and source.name == ".sync-state.json":
                states.append(json.loads(source.read_text()))

        with patch.object(sender.subprocess, "run", side_effect=run):
            result = sender.sync_metadata(
                self.source,
                "m2sync@node-0:/srv/aiops/m2/ground-truth/incoming",
                retry_delay_s=0,
            )

        self.assertEqual([item["state"] for item in states], ["syncing", "complete"])
        self.assertEqual(states[0]["sync_id"], states[1]["sync_id"])
        self.assertEqual(result["run_directory_count"], 1)
        metadata_call = calls[1]
        self.assertIn("--delay-updates", metadata_call)
        self.assertIn("--exclude=*", metadata_call)
        self.assertIn("--include=run.finished.ndjson", metadata_call)
        self.assertNotIn("--include=k6-summary.log", metadata_call)
        self.assertNotIn("--delete", metadata_call)

    def test_failed_partial_transfer_leaves_sync_in_progress(self):
        states = []
        data_attempts = 0

        def run(command, **kwargs):
            nonlocal data_attempts
            source = Path(command[-2])
            if source.is_file() and source.name == ".sync-state.json":
                states.append(json.loads(source.read_text()))
                return
            data_attempts += 1
            raise subprocess.CalledProcessError(23, command)

        with patch.object(sender.subprocess, "run", side_effect=run), patch.object(
            sender.time, "sleep"
        ) as sleep:
            with self.assertRaisesRegex(RuntimeError, "CalledProcessError"):
                sender.sync_metadata(
                    self.source,
                    "m2sync@node-0:/srv/aiops/m2/ground-truth/incoming",
                    attempts=3,
                    retry_delay_s=0,
                )

        self.assertEqual(data_attempts, 3)
        self.assertEqual([item["state"] for item in states], ["syncing"])
        self.assertEqual(sleep.call_count, 2)


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.runs = self.root / "incoming"
        self.runs.mkdir()
        self.quarantine = self.root / "quarantine"
        self.metrics = self.root / "metrics" / "ground_truth.prom"
        self.run_id = str(uuid4())
        self.run_dir = self.runs / self.run_id
        self.run_dir.mkdir()
        self.config = b'{"scenario":"healthy_variable"}\n'
        self.config_hash = hashlib.sha256(self.config).hexdigest()
        self.started = {
            "run_id": self.run_id,
            "target_id": "s3.lab-api",
            "scenario": "healthy_variable",
            "start_utc": "2026-12-20T18:00:00Z",
            "status": "running",
            "config_hash": self.config_hash,
            "expected_symptoms": [],
        }
        self.finished = {
            "run_id": self.run_id,
            "end_utc": "2026-12-20T18:01:00Z",
            "duration_s": 60,
            "status": "completed",
            "exit_code": 0,
        }
        self.write_complete_run()
        self.write_state("complete", 1)

    def tearDown(self):
        self.temp.cleanup()

    def write_complete_run(self):
        (self.run_dir / "config.json").write_bytes(self.config)
        (self.run_dir / "run.started.ndjson").write_text(
            json.dumps(self.started) + "\n", encoding="utf-8"
        )
        (self.run_dir / "run.finished.ndjson").write_text(
            json.dumps(self.finished) + "\n", encoding="utf-8"
        )

    def write_state(self, state, count):
        (self.runs / ".sync-state.json").write_text(
            json.dumps({
                "version": 1,
                "state": state,
                "sync_id": "test-sync",
                "started_at": "2026-12-20T18:02:00Z",
                "completed_at": (
                    "2026-12-20T18:03:00Z" if state == "complete" else None
                ),
                "run_directory_count": count,
            }),
            encoding="utf-8",
        )

    @patch.object(worker, "import_with_retries")
    def test_complete_sync_imports_and_writes_atomic_metrics(self, import_runs):
        import_runs.return_value = RunWriteResult(1, 0, 0)
        output = StringIO()
        with redirect_stdout(output):
            result = worker.process_once(
                self.runs,
                self.quarantine,
                self.metrics,
                retry_delay_s=0,
            )

        self.assertEqual(result, 0)
        import_runs.assert_called_once()
        self.assertTrue((self.run_dir / "run.started.ndjson").exists())
        metrics = self.metrics.read_text()
        self.assertIn("aiops_ground_truth_import_inserted 1", metrics)
        self.assertIn("aiops_ground_truth_import_backlog_runs 0", metrics)
        self.assertIn('"event": "ground_truth_import_succeeded"', output.getvalue())
        self.assertNotIn(self.run_id, output.getvalue())

    @patch.object(worker, "import_with_retries")
    def test_in_progress_sync_does_not_import_partial_files(self, import_runs):
        self.write_state("syncing", 1)
        with redirect_stdout(StringIO()):
            result = worker.process_once(self.runs, self.quarantine, self.metrics)
        self.assertEqual(result, 0)
        import_runs.assert_not_called()
        self.assertIn("aiops_ground_truth_sync_complete 0", self.metrics.read_text())

    @patch.object(worker, "import_with_retries")
    def test_inventory_mismatch_does_not_import(self, import_runs):
        self.write_state("complete", 2)
        with redirect_stdout(StringIO()):
            result = worker.process_once(self.runs, self.quarantine, self.metrics)
        self.assertEqual(result, 0)
        import_runs.assert_not_called()

    @patch.object(worker, "import_with_retries")
    def test_sync_generation_change_during_snapshot_skips_import(self, import_runs):
        original_run_directories = worker.run_directories
        changed = False

        def change_generation_during_copy(root):
            nonlocal changed
            directories = original_run_directories(root)
            if root == self.runs and not changed:
                changed = True
                self.write_state("syncing", 1)
            return directories

        with patch.object(
            worker, "run_directories", side_effect=change_generation_during_copy
        ), redirect_stdout(StringIO()) as output:
            result = worker.process_once(self.runs, self.quarantine, self.metrics)

        self.assertEqual(result, 0)
        import_runs.assert_not_called()
        self.assertIn("sync_generation_changed", output.getvalue())
        self.assertIn("aiops_ground_truth_sync_complete 0", self.metrics.read_text())

    @patch.object(worker, "import_with_retries")
    def test_corrupt_snapshot_copy_is_rejected_before_import(self, import_runs):
        copyfile = worker.shutil.copyfile

        def corrupt_copy(source, destination):
            copyfile(source, destination)
            if Path(source).name == "config.json":
                Path(destination).write_bytes(b"corrupt snapshot")

        with patch.object(
            worker.shutil, "copyfile", side_effect=corrupt_copy
        ), redirect_stdout(StringIO()) as output:
            result = worker.process_once(
                self.runs, self.quarantine, self.metrics
            )

        self.assertEqual(result, 0)
        import_runs.assert_not_called()
        self.assertIn("sync_snapshot_invalid", output.getvalue())
        self.assertIn("aiops_ground_truth_sync_complete 0", self.metrics.read_text())

    @patch.object(worker, "import_with_retries")
    def test_unfinished_run_is_pending_and_preserved(self, import_runs):
        (self.run_dir / "run.finished.ndjson").unlink()
        with redirect_stdout(StringIO()):
            result = worker.process_once(self.runs, self.quarantine, self.metrics)
        self.assertEqual(result, 0)
        import_runs.assert_not_called()
        self.assertTrue((self.run_dir / "run.started.ndjson").exists())
        metrics = self.metrics.read_text()
        self.assertIn("aiops_ground_truth_import_pending_runs 1", metrics)
        self.assertIn("aiops_ground_truth_import_backlog_runs 1", metrics)

    @patch.object(worker, "import_with_retries")
    def test_invalid_config_hash_is_quarantined_without_source_deletion(self, import_runs):
        (self.run_dir / "config.json").write_text("different", encoding="utf-8")
        import_runs.return_value = None
        with redirect_stdout(StringIO()):
            result = worker.process_once(self.runs, self.quarantine, self.metrics)
        self.assertEqual(result, 0)
        import_runs.assert_not_called()
        self.assertTrue((self.run_dir / "run.started.ndjson").exists())
        quarantined = list(self.quarantine.iterdir())
        self.assertEqual(len(quarantined), 1)
        audit = json.loads((quarantined[0] / "quarantine.json").read_text())
        self.assertEqual(audit["reason_code"], "ValueError")

    @patch.object(worker, "import_with_retries")
    def test_oversized_metadata_is_quarantined_without_copying_large_file(self, import_runs):
        (self.run_dir / "timeline.ndjson").write_bytes(
            b"x" * (worker.MAX_METADATA_FILE_BYTES + 1)
        )
        with redirect_stdout(StringIO()):
            result = worker.process_once(self.runs, self.quarantine, self.metrics)
        self.assertEqual(result, 0)
        import_runs.assert_not_called()
        quarantined = next(self.quarantine.iterdir())
        self.assertFalse((quarantined / "timeline.ndjson").exists())
        self.assertTrue((self.run_dir / "timeline.ndjson").exists())

    @patch.object(worker, "time")
    def test_database_unavailable_retries_are_bounded(self, mocked_time):
        os.environ.update({
            "PGHOST": "postgres",
            "PGPORT": "5432",
            "PGDATABASE": "aiops",
            "PGUSER": "aiops_ingest_svc",
            "PGPASSWORD": "test-only-value",
        })
        calls = []

        def unavailable(**kwargs):
            calls.append(kwargs)
            raise psycopg.OperationalError("offline")

        with self.assertRaisesRegex(RuntimeError, "OperationalError"):
            worker.import_with_retries(
                [object()],
                attempts=3,
                retry_delay_s=0,
                connect=unavailable,
            )
        self.assertEqual(len(calls), 3)
        self.assertEqual(mocked_time.sleep.call_count, 2)

    def test_previous_success_metric_is_preserved(self):
        self.metrics.parent.mkdir(parents=True)
        self.metrics.write_text(
            "aiops_ground_truth_import_last_success_timestamp_seconds 123\n"
        )
        self.write_state("syncing", 1)
        worker.process_once(self.runs, self.quarantine, self.metrics)
        self.assertIn(
            "aiops_ground_truth_import_last_success_timestamp_seconds 123.0",
            self.metrics.read_text(),
        )

    @patch.object(worker, "process_once")
    def test_concurrent_worker_is_skipped_by_lock(self, process):
        lock_path = self.root / "state" / "import.lock"
        lock_path.parent.mkdir()
        with lock_path.open("a") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            output = StringIO()
            with redirect_stdout(output):
                result = worker.main([
                    "--runs-dir", str(self.runs),
                    "--quarantine-dir", str(self.quarantine),
                    "--metrics-file", str(self.metrics),
                    "--lock-file", str(lock_path),
                ])
        self.assertEqual(result, 0)
        process.assert_not_called()
        self.assertIn('"reason": "already_running"', output.getvalue())

    @patch.object(worker, "import_with_retries")
    def test_repeated_worker_run_uses_same_source_idempotently(self, import_runs):
        import_runs.side_effect = [
            RunWriteResult(1, 0, 0),
            RunWriteResult(0, 0, 1),
        ]
        with redirect_stdout(StringIO()):
            self.assertEqual(
                worker.process_once(self.runs, self.quarantine, self.metrics),
                0,
            )
            self.assertEqual(
                worker.process_once(self.runs, self.quarantine, self.metrics),
                0,
            )
        self.assertEqual(import_runs.call_count, 2)
        self.assertEqual(import_runs.call_args.args[0][0].run_id, self.run_id)
        self.assertTrue((self.run_dir / "run.finished.ndjson").exists())


if __name__ == "__main__":
    unittest.main()
