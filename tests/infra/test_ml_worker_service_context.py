"""CI root-only permission smoke in disposable paths, never a service deployment."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


@unittest.skipUnless(
    os.geteuid() == 0 and shutil.which("setpriv"), "root and setpriv required"
)
class ServiceContext(unittest.TestCase):
    def test_nonroot_can_read_approved_files_but_cannot_write_or_read_other_identity(
        self,
    ):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            root.chmod(0o755)
            private = root / "ml"
            private.mkdir()
            os.chown(private, 0, 10001)
            private.chmod(0o710)
            release = private / "release"
            release.mkdir()
            os.chown(release, 0, 10001)
            release.chmod(0o750)
            model = release / "registry.json"
            model.write_text("{}")
            os.chown(model, 0, 10001)
            model.chmod(0o440)
            secret = private / "pgpass"
            secret.write_text("fixture only")
            os.chown(secret, 10001, 10001)
            secret.chmod(0o400)

            def run(uid, code):
                return subprocess.run(
                    [
                        "setpriv",
                        "--reuid=" + str(uid),
                        "--regid=" + str(uid),
                        "--clear-groups",
                        "python3",
                        "-B",
                        "-c",
                        code,
                    ],
                    capture_output=True,
                    timeout=10,
                ).returncode

            for file in (model, secret):
                self.assertEqual(run(10001, "open(" + repr(str(file)) + ").read()"), 0)
                self.assertNotEqual(
                    run(10002, "open(" + repr(str(file)) + ").read()"), 0
                )
                self.assertNotEqual(
                    run(10001, "open(" + repr(str(file)) + ',"w").write("changed")'), 0
                )
