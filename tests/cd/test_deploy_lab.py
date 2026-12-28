"""Offline fault injection for release transactions; no daemon or live service."""

import copy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deploy/cd"))
import deploy_lab as d


def manifest(number):
    return {
        "schema_version": 1,
        "service": "lab-api",
        "source": "aliiios/aiops-pfs",
        "commit": str(number) * 40,
        "ci_run": number,
        "ci_attempt": 1,
        "release_run": number,
        "release_attempt": 1,
        "version": f"v0.{number}.1",
        "image": "ghcr.io/aliiios/aiops-lab-api@sha256:" + str(number) * 64,
        "scan": "trivy-critical-passed",
    }


class Backend:
    def __init__(self):
        self.current = {
            "image": "sha256:" + "0" * 64,
            "mounts": [["volume", "existing_lab_data", "/data", True]],
        }
        self.active = True
        self.calls = []
        self.failures = 0
        self.drift_mount = False

    def preflight(self):
        self.calls.append("preflight")

    def snapshot(self):
        return copy.deepcopy(self.current)

    def image(self, descriptor, pull=False):
        self.calls.append(("image", descriptor["image"], pull))
        return descriptor["image"]

    def activate(self, descriptor):
        self.calls.append(("activate", descriptor["image"]))
        self.current = copy.deepcopy(descriptor)
        if self.drift_mount:
            self.current["mounts"] = []
            self.drift_mount = False

    def smoke(self):
        if self.failures:
            self.failures -= 1
            raise ValueError("smoke")

    def traffic_active(self):
        return self.active

    def traffic(self, active):
        self.calls.append(("traffic", active))
        self.active = active


class DeploymentTests(unittest.TestCase):
    @patch.object(d.subprocess, "run")
    def test_daemon_failure_does_not_expose_auth_output(self, run):
        run.return_value.returncode = 1
        run.return_value.stdout = "token=DO_NOT_LOG"
        run.return_value.stderr = "password=DO_NOT_LOG"
        with self.assertRaises(ValueError) as caught:
            d.command("docker", "pull", manifest(1)["image"])
        self.assertNotIn("DO_NOT_LOG", str(caught.exception))

    @patch.object(d.socket, "gethostname", return_value="node2")
    @patch.object(d.Docker, "snapshot")
    @patch.object(d, "command")
    def test_preflight_rejects_resource_port_and_volume_drift(
        self, command, snapshot, hostname
    ):
        import json

        model = {
            "services": {
                "lab-api": {
                    "cpus": 1,
                    "mem_limit": 268435456,
                    "ports": [
                        {
                            "host_ip": "10.10.1.3",
                            "published": "8081",
                            "target": 8080,
                            "protocol": "tcp",
                        }
                    ],
                }
            }
        }
        snapshot.return_value = {"mounts": []}
        command.side_effect = lambda *args: (
            json.dumps(model)
            if args[:2] == ("docker", "compose")
            else "aiops-k6-continuous"
            if args[:2] == ("docker", "ps")
            else ""
        )
        d.Docker().preflight()
        for bad in (
            {"cpus": 2},
            {"privileged": True},
            {"ports": []},
            {"volumes": [{"type": "bind", "source": "/unexpected", "target": "/data"}]},
        ):
            with (
                patch.dict(model["services"]["lab-api"], bad),
                self.assertRaises(ValueError),
            ):
                d.Docker().preflight()
        hostname.return_value = "node0"
        with self.assertRaisesRegex(ValueError, "node2"):
            d.Docker().preflight()

    def test_shared_scenario_lock_prevents_overlap_and_rejects_symlinks(self):
        with patch.object(d, "LOCK", self.root / "scenario.lock"):
            with (
                d.scenario_lock(),
                self.assertRaises(BlockingIOError),
                d.scenario_lock(),
            ):
                self.fail("overlapping transaction")
            d.LOCK.unlink()
            d.LOCK.symlink_to(self.base)
            with self.assertRaises(OSError), d.scenario_lock():
                self.fail("followed symlink")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.base = self.root / "compose.yml"
        self.base.write_text("approved compose")
        for name, value in [("STATE", self.root), ("BASE", self.base)]:
            p = patch.object(d, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.backend = Backend()

    def test_two_releases_then_nminus1_preserve_volumes(self):
        mounts = self.backend.snapshot()["mounts"]
        d.transact(self.backend, "apply", manifest(1))
        d.transact(self.backend, "apply", manifest(2))
        state = d.read(self.root / "state.json")
        self.assertEqual(state["previous"]["release"], manifest(1))
        d.transact(self.backend, "rollback")
        self.assertEqual(self.backend.current["image"], manifest(1)["image"])
        self.assertEqual(self.backend.current["mounts"], mounts)
        self.assertTrue(self.backend.active)
        self.assertIsNone(d.read(self.root / "state.json")["previous"])

    def test_idempotent_apply_does_not_restart_or_rotate_previous(self):
        d.transact(self.backend, "apply", manifest(1))
        previous = (self.root / "state.json").read_bytes()
        self.backend.calls.clear()
        self.assertIn("Unchanged", d.transact(self.backend, "apply", manifest(1)))
        self.assertFalse(
            any(c[0] in ("activate", "traffic") for c in self.backend.calls)
        )
        self.assertEqual(previous, (self.root / "state.json").read_bytes())

    def test_failed_smoke_restores_before_and_retains_release_state(self):
        d.transact(self.backend, "apply", manifest(1))
        state = (self.root / "state.json").read_bytes()
        original_activate = self.backend.activate

        def activate(target):
            original_activate(target)
            if target["image"] == manifest(2)["image"]:
                self.backend.failures = 1

        self.backend.activate = activate
        with self.assertRaisesRegex(ValueError, "smoke"):
            d.transact(self.backend, "apply", manifest(2))
        self.assertEqual(self.backend.current["image"], manifest(1)["image"])
        self.assertEqual((self.root / "state.json").read_bytes(), state)
        self.assertFalse((self.root / "pending.json").exists())

    def test_late_commit_error_restores_previous_state_and_runtime(self):
        d.transact(self.backend, "apply", manifest(1))
        old = d.read(self.root / "state.json")
        atomic = d.atomic

        def fail_after_commit(path, value):
            atomic(path, value)
            if path.name == "state.json" and value["current"]["release"] == manifest(2):
                raise OSError("commit acknowledgement lost")

        with (
            patch.object(d, "atomic", side_effect=fail_after_commit),
            self.assertRaises(OSError),
        ):
            d.transact(self.backend, "apply", manifest(2))
        self.assertEqual(d.read(self.root / "state.json"), old)
        self.assertEqual(self.backend.current["image"], manifest(1)["image"])
        self.assertFalse((self.root / "pending.json").exists())

    def test_mount_change_triggers_restore(self):
        d.transact(self.backend, "apply", manifest(1))
        self.backend.drift_mount = True
        with self.assertRaisesRegex(ValueError, "mount identity"):
            d.transact(self.backend, "apply", manifest(2))
        self.assertEqual(self.backend.current["mounts"][0][1], "existing_lab_data")

    def test_failed_restore_leaves_pending_and_blocks_apply(self):
        d.transact(self.backend, "apply", manifest(1))
        original_activate = self.backend.activate

        def activate(target):
            original_activate(target)
            self.backend.failures = 1

        self.backend.activate = activate
        with self.assertRaises(ValueError):
            d.transact(self.backend, "apply", manifest(2))
        self.assertTrue((self.root / "pending.json").exists())
        self.assertFalse(self.backend.active)
        with self.assertRaisesRegex(ValueError, "Interrupted"):
            d.transact(self.backend, "apply", manifest(2))
        self.backend.activate = original_activate
        self.backend.failures = 0
        d.transact(self.backend, "rollback")
        self.assertEqual(
            d.read(self.root / "state.json")["current"]["release"], manifest(1)
        )
        self.assertFalse((self.root / "pending.json").exists())

    def test_compose_drift_and_missing_previous_refuse_before_changes(self):
        with self.assertRaisesRegex(ValueError, "No retained"):
            d.transact(self.backend, "rollback")
        d.transact(self.backend, "apply", manifest(1))
        self.base.write_text("unexpected")
        self.backend.calls.clear()
        with self.assertRaisesRegex(ValueError, "Compose drift"):
            d.transact(self.backend, "apply", manifest(2))
        self.assertNotIn(("traffic", False), self.backend.calls)

    def test_invalid_manifest_refuses_before_traffic_change(self):
        bad = manifest(1)
        bad["image"] = "ghcr.io/aliiios/aiops-lab-api:latest"
        with self.assertRaises(ValueError):
            d.transact(self.backend, "apply", bad)
        self.assertNotIn(("traffic", False), self.backend.calls)

    def test_uncached_release_failure_leaves_traffic_and_state_unchanged(self):
        image = self.backend.image

        def unavailable(target, pull=False):
            if pull:
                raise ValueError("pull failed")
            return image(target, pull)

        self.backend.image = unavailable
        with self.assertRaisesRegex(ValueError, "pull failed"):
            d.transact(self.backend, "apply", manifest(1))
        self.assertTrue(self.backend.active)
        self.assertFalse((self.root / "pending.json").exists())
        self.assertFalse((self.root / "state.json").exists())

    def test_stopped_traffic_remains_stopped(self):
        self.backend.active = False
        d.transact(self.backend, "apply", manifest(1))
        self.assertFalse(self.backend.active)
        self.assertFalse(any(c[0] == "traffic" for c in self.backend.calls))

    def test_pending_recovery_does_not_require_running_new_application(self):
        d.transact(self.backend, "apply", manifest(1))
        state = d.read(self.root / "state.json")
        d.atomic(
            self.root / "pending.json",
            {
                "before": state["current"],
                "resume_traffic": True,
                "base_sha256": state["base_sha256"],
                "state_before": state,
            },
        )
        self.backend.current["running"] = False
        d.transact(self.backend, "rollback")
        self.assertEqual(d.read(self.root / "state.json"), state)
        self.assertTrue(self.backend.active)

    @patch.object(d, "command")
    def test_compose_activation_never_builds_or_deletes_volumes(self, command):
        d.Docker().activate({"image": manifest(1)["image"]})
        argv = command.call_args.args
        self.assertEqual(
            argv[-8:],
            (
                "up",
                "-d",
                "--no-build",
                "--pull",
                "never",
                "--no-deps",
                "--force-recreate",
                "lab-api",
            ),
        )
        for flag in (
            "down",
            "prune",
            "--volumes",
            "-v",
            "--renew-anon-volumes",
            "--build",
        ):
            self.assertNotIn(flag, argv)
        self.assertEqual(argv[-1], "lab-api")

    @patch.object(d.time, "sleep")
    @patch.object(d, "urlopen")
    def test_smoke_requires_health_application_and_metric_contract(
        self, urlopen, sleep
    ):
        response = urlopen.return_value.__enter__.return_value
        response.status = 200
        response.read.side_effect = [
            b"Healthy",
            b"AIOps Lab Application",
            b"app_requests_total 1\napp_errors_total 0\n",
        ]
        d.Docker().smoke()
        self.assertEqual(urlopen.call_count, 3)
        response.read.side_effect = None
        response.read.return_value = b"wrong application"
        with self.assertRaisesRegex(ValueError, "smoke"):
            d.Docker().smoke()

    @patch.object(d, "command")
    def test_image_requires_digest_revision_and_platform(self, command):
        target = {"image": manifest(1)["image"], "release": manifest(1)}
        metadata = {
            "RepoDigests": [target["image"]],
            "Os": "linux",
            "Architecture": "amd64",
            "Id": "local-id",
            "Config": {"Labels": {"org.opencontainers.image.revision": "1" * 40}},
        }
        import json

        for field, bad in [
            ("RepoDigests", []),
            ("Architecture", "arm64"),
            ("Config", {"Labels": {}}),
        ]:
            command.return_value = json.dumps([dict(metadata, **{field: bad})])
            with self.assertRaises(ValueError):
                d.Docker().image(target)
        command.return_value = json.dumps([metadata])
        self.assertEqual(d.Docker().image(target), "local-id")
