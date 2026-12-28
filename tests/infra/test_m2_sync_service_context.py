"""Root-context smoke for the systemd sender privilege boundary."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from infra.ansible.files import m2_sync as m


@unittest.skipUnless(os.geteuid() == 0 and shutil.which("runuser") and
                     shutil.which("rsync") and shutil.which("rrsync"),
                     "requires root, runuser, rsync and rrsync")
class ServiceContextSmoke(unittest.TestCase):
    def test_root_prepares_protected_snapshot_and_sender_transfers_complete_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            root.chmod(0o755)
            source = root / "runs"
            source.mkdir(mode=0o700)
            run = source / str(uuid4())
            run.mkdir(mode=0o700)
            config = run / "config.json"
            config.write_text("{}")
            (run / "run.started.ndjson").write_text(json.dumps({
                "run_id": run.name, "scenario": "healthy_variable", "status": "running",
                "config_hash": __import__("hashlib").sha256(b"{}").hexdigest(),
            }))
            (run / "run.finished.ndjson").write_text(json.dumps({
                "run_id": run.name, "status": "completed", "exit_code": 0,
            }))
            (run / "timeline.ndjson").write_text("{}\n")

            runtime = root / "runtime"
            runtime.mkdir(mode=0o2750)
            nobody = __import__("pwd").getpwnam("nobody")
            os.chown(runtime, 0, nobody.pw_gid)
            os.chmod(runtime, 0o2750)
            batch = runtime / "batch"
            inbox = root / "inbox"
            inbox.mkdir(mode=0o2750)
            os.chown(inbox, nobody.pw_uid, nobody.pw_gid)
            os.chmod(inbox, 0o2750)
            shell = root / "forced-shell"
            shell.write_text(
                "#!/bin/sh\nshift 3\nexport SSH_ORIGINAL_COMMAND=\"$*\"\n"
                f"umask 027 && exec /usr/bin/rrsync -wo -no-del -munge {inbox}\n")
            shell.chmod(0o755)
            lock = runtime / "send.lock"

            diagnostics = []
            actual_run = subprocess.run

            def capture_rsync_failure(command, **kwargs):
                result = actual_run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    timeout=kwargs.get("timeout"), text=True)
                if result.returncode:
                    diagnostics.append(result.stderr)
                    raise subprocess.CalledProcessError(result.returncode, command,
                                                        result.stdout, result.stderr)
                return result

            with patch.object(m, "SOURCE", source), patch.object(m, "BATCH", batch), \
                    patch.object(m, "RUNTIME", runtime), patch.object(m, "LOCK", lock), \
                    patch.object(m, "SENDER_USER", "nobody"), \
                    patch.object(m, "SSH", str(shell)), \
                    patch.object(m.subprocess, "run", side_effect=capture_rsync_failure), \
                    patch.object(m.time, "sleep"):
                try:
                    m.send_batch(source, batch)
                except RuntimeError as exc:
                    self.fail(f"restricted rsync failed: {diagnostics}; {exc}")

            self.assertEqual((inbox / m.MARKER).stat().st_uid, nobody.pw_uid)
            marker = json.loads((inbox / m.MARKER).read_text())
            self.assertEqual(marker["state"], "complete")
            self.assertEqual(marker["run_directory_count"], 1)
            self.assertTrue((inbox / run.name / "config.json").is_file())
            self.assertEqual(run.stat().st_mode & 0o777, 0o700)
            self.assertEqual((inbox / m.MARKER).stat().st_mode & 0o777, 0o640)
            self.assertEqual(batch.stat().st_gid, nobody.pw_gid)
            self.assertEqual(batch.stat().st_mode & 0o7777, 0o2750)


if __name__ == "__main__":
    unittest.main()
