"""Offline transfer tests. Run with M2's data package on PYTHONPATH for worker coverage."""
import hashlib
import multiprocessing
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from infra.ansible.files import m2_sync as m


def hold_sync(batch, entered, release):
    def send(_path):
        entered.set()
        if not release.wait(5):
            raise TimeoutError("test sender was not released")

    m.sync(Path(batch), send)


def hold_batch(source, batch, entered, release):
    original = m._snapshot

    def snapshot(src, dest):
        original(src, dest)
        entered.set()
        if not release.wait(5):
            raise TimeoutError("test snapshot was not released")

    m._snapshot = snapshot
    m.transfer = lambda _path: None
    m.send_batch(Path(source), Path(batch))


def observe_batch(source, batch, entered):
    m._snapshot = lambda _src, _dest: entered.set()
    m.transfer = lambda _path: None
    m.send_batch(Path(source), Path(batch))


def observe_sync(batch, entered):
    m.sync(Path(batch), lambda _path: entered.set())


class Fixtures:
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / "runs"
        self.src.mkdir()
        self.batch = self.root / "batch"
        lock = patch.object(m, "LOCK", self.root / "sync.lock")
        lock.start()
        self.addCleanup(lock.stop)

    def record(self, scenario="healthy_variable", status="completed", name=None):
        d = self.src / (name or str(uuid4()))
        d.mkdir(mode=0o700)
        (d / "config.json").write_bytes(b"{}")
        (d / "timeline.ndjson").write_text("{}\n")
        a = dict(run_id=d.name, scenario=scenario, config_hash=hashlib.sha256(b"{}").hexdigest(),
                 status="running", target_id="s3.lab-api", start_utc="2026-12-20T18:00:00Z",
                 expected_symptoms=[])
        (d / "run.started.ndjson").write_text(json.dumps(a))
        if status:
            b = dict(run_id=d.name, status=status, exit_code=int(status != "completed"),
                     end_utc="2026-12-20T18:01:00Z", duration_s=60)
            (d / "run.finished.ndjson").write_text(json.dumps(b))
        return d

    def prepare(self):
        m.snapshot(self.src, self.batch)


class SyncTests(Fixtures, unittest.TestCase):
    def test_immutable_audit_and_active(self):
        active = self.record(status=None)
        failed = self.record(status="failed_or_interrupted")
        cf = self.record(name=m.CF6C)
        scenario = self.record("container_failure_validation")
        flagged = self.record()
        finish = flagged / "run.finished.ndjson"
        finish.write_text(json.dumps(dict(json.loads(finish.read_text()), exclude_from_ml=True)))
        (cf / "config.json").chmod(0o600)
        (cf / "k6-summary.log").write_text("private")
        self.prepare()
        self.assertFalse((self.batch / active.name).exists())
        self.assertTrue((self.batch / failed.name / "run.finished.ndjson").exists())
        self.assertEqual((cf / "config.json").stat().st_mode & 0o777, 0o600)
        self.assertEqual(cf.stat().st_mode & 0o777, 0o700)
        for item in (cf, scenario, flagged):
            audit = self.batch / ".audit" / item.name
            self.assertEqual({p.name for p in audit.iterdir()}, set(m.FILES))
            for name in m.FILES:
                self.assertEqual((audit / name).read_bytes(), (item / name).read_bytes())

    def test_invalid(self):
        d = self.record()
        (d / "config.json").write_bytes(b"tampered")
        with self.assertRaises(ValueError):
            self.prepare()

    def test_symlinks(self):
        d = self.record()
        (d / "timeline.ndjson").unlink()
        (d / "timeline.ndjson").symlink_to(d / "config.json")
        with self.assertRaises(OSError):
            self.prepare()

    def test_publish_only_numeric_worker_metrics(self):
        source, target = self.root / "input", self.root / "output"
        source.write_text("aiops_ground_truth_sync_complete 1\n")
        source.chmod(0o600)
        m.relay(source, target)
        self.assertEqual(target.read_bytes(), source.read_bytes())
        self.assertEqual(target.stat().st_mode & 0o777, 0o644)
        self.assertEqual(source.stat().st_mode & 0o777, 0o600)
        source.write_text("private text\n")
        with self.assertRaises(ValueError):
            m.relay(source, target)
        self.assertNotIn("private", target.read_text())

    @patch.object(m.time, "sleep")
    @patch.object(m.subprocess, "run", side_effect=OSError)
    def test_retry_limit(self, run, sleep):
        with self.assertRaises(RuntimeError):
            m.transfer(self.root)
        self.assertEqual(run.call_count, 3)
        self.assertEqual(sleep.call_count, 2)
        self.assertIn("StrictHostKeyChecking=yes", m.SSH)


@unittest.skipUnless(shutil.which("rrsync") and shutil.which("rsync"), "requires rsync tools")
class RestrictedTests(Fixtures, unittest.TestCase):
    def configure(self):
        self.dst = self.root / "incoming"
        self.dst.mkdir()
        self.dst.chmod(0o2750)
        self.shim = self.root / "local-shell"
        # Emulate sshd's forced command. Both rsync executables are real.
        self.shim.write_text('#!/bin/sh\nshift 3\nexport SSH_ORIGINAL_COMMAND="$*"\n'
                             'umask 027 && exec /usr/bin/rrsync -wo -no-del -munge "$INBOX"\n')
        self.shim.chmod(0o700)
        env = patch.dict(os.environ, INBOX=str(self.dst))
        env.start()
        self.addCleanup(env.stop)
        self.states = []

    def send(self, source):
        m.transfer(source, str(self.shim), sender_user=False)
        self.states.append(json.loads((self.dst / m.MARKER).read_text()))

    def test_restricted(self):
        self.configure()
        for cmd in ("id", "rsync --server --sender -r . ./",
                    "rsync --server --delete -r . ./", "rsync --server -r . ../escape"):
            result = subprocess.run([str(self.shim), "-l", "user", "host", cmd],
                                    capture_output=True, timeout=5, stdin=subprocess.DEVNULL)
            self.assertIn(b"rrsync", result.stderr.lower(), cmd)
            self.assertNotEqual(result.returncode, 0)

    def test_transfer_and_replay(self):
        self.configure()
        d = self.record()
        self.record(name=m.CF6C)
        self.prepare()
        m.sync(self.batch, self.send)
        self.assertEqual([x["state"] for x in self.states], ["syncing", "syncing", "complete"])
        self.assertEqual(len({x["sync_id"] for x in self.states}), 1)
        self.assertEqual(self.states[-1]["run_directory_count"], 1)
        self.assertTrue((self.dst / ".audit" / m.CF6C / "config.json").exists())
        dest = self.dst / d.name
        for folder in (dest, self.dst):
            self.assertEqual(folder.stat().st_mode & 0o7777, 0o2750)
        for name in m.FILES:
            self.assertEqual((dest / name).read_bytes(), (d / name).read_bytes())
            self.assertEqual((dest / name).stat().st_mode & 0o777, 0o640)
        self.assertEqual((self.dst / m.MARKER).stat().st_mode & 0o777, 0o640)
        (dest / "config.json").write_text("existing")
        m.sync(self.batch, self.send)
        self.assertEqual((dest / "config.json").read_text(), "existing")
        self.assertNotEqual(self.states[0]["sync_id"], self.states[-1]["sync_id"])

    def test_interrupted_batch(self):
        self.configure()
        self.record()
        self.prepare()

        def fail(path):
            if path.is_dir():
                raise OSError
            self.send(path)

        with self.assertRaises(OSError):
            m.sync(self.batch, fail)
        self.assertEqual(self.states[-1]["state"], "syncing")

    def test_concurrent_senders_serialize_marker_updates(self):
        context = multiprocessing.get_context("fork")
        entered = context.Event()
        release = context.Event()
        second_entered = context.Event()
        lock = self.root / "sync.lock"
        with patch.object(m, "LOCK", lock):
            self.batch.mkdir()
            (self.batch / str(uuid4())).mkdir()
            first = context.Process(target=hold_sync, args=(str(self.batch), entered, release))
            second = context.Process(target=observe_sync, args=(str(self.batch), second_entered))
            first.start()
            self.assertTrue(entered.wait(5))
            second.start()
            time.sleep(0.2)
            self.assertFalse(second_entered.is_set())
            release.set()
            first.join(5)
            second.join(5)
        self.assertEqual(first.exitcode, 0)
        self.assertEqual(second.exitcode, 0)
        self.assertTrue(second_entered.is_set())

    def test_send_batch_holds_one_lock_across_snapshot_and_transfer(self):
        context = multiprocessing.get_context("fork")
        entered = context.Event()
        release = context.Event()
        second_entered = context.Event()
        lock = self.root / "sync.lock"
        with patch.object(m, "LOCK", lock):
            self.record()
            first = context.Process(target=hold_batch,
                                    args=(str(self.src), str(self.batch), entered, release))
            second = context.Process(target=observe_batch,
                                     args=(str(self.src), str(self.batch), second_entered))
            first.start()
            self.assertTrue(entered.wait(5))
            second.start()
            time.sleep(0.2)
            self.assertFalse(second_entered.is_set())
            release.set()
            first.join(5)
            second.join(5)
        self.assertEqual(first.exitcode, 0)
        self.assertEqual(second.exitcode, 0)
        self.assertTrue(second_entered.is_set())


    def test_m2_worker(self):
        try:
            from data.datasets import ground_truth_worker as worker
            from data.datasets.run_repository import RunWriteResult
        except ImportError as exc:
            self.skipTest(str(exc))
        self.configure()
        d = self.record()
        self.record("container_failure_validation", name=m.CF6C)
        self.record(status=None)
        self.prepare()
        metrics = self.root / "ground_truth.prom"
        worker_path = self.root / "ground-truth" / "incoming"
        worker_path.parent.mkdir(mode=0o700)
        worker_path.symlink_to(self.dst)

        def process():
            self.assertEqual(worker.process_once(worker_path, self.root / "quarantine", metrics,
                                                 attempts=1, retry_delay_s=0), 0)

        with patch.object(worker, "import_with_retries", return_value=RunWriteResult(1, 0, 0)) as db:
            def send(path):
                self.send(path)
                process()
            m.sync(self.batch, send)
            db.assert_called_once()
            self.assertEqual([r.run_id for r in db.call_args.args[0]], [d.name])
            m.relay(metrics, self.root / "export.prom")
            self.assertIn("aiops_ground_truth_sync_complete 1\n", metrics.read_text())
            (self.dst / str(uuid4())).mkdir()
            process()
            db.assert_called_once()
