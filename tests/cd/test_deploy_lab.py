"""Offline fault injection for release transactions; no daemon or live service."""

import copy
import json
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
        if self.active:
            raise AssertionError("Application recreation while producer is active")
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

    def traffic_stopped(self):
        return not self.active

    def traffic(self, active):
        self.calls.append(("traffic", active))
        self.active = active


class DeploymentTests(unittest.TestCase):
    control_sha = "f" * 64

    def opt_in(self, release=None):
        return d.transact(
            self.backend,
            "apply",
            release or manifest(1),
            allow_degradation=True,
            degradation_control_sha256=self.control_sha,
        )

    def test_same_digest_late_write_failure_never_exposes_rollback_to_running_traffic(
        self,
    ):
        d.transact(self.backend, "apply", manifest(1))
        prior = d.read(self.root / "state.json")
        original_atomic = d.atomic
        events = []
        activate, traffic, smoke = (
            self.backend.activate,
            self.backend.traffic,
            self.backend.smoke,
        )

        def activate_paused(target):
            self.assertFalse(self.backend.active)
            events.append(("activate", d.degradation(target)[0]))
            activate(target)

        def record_traffic(active):
            if active:
                self.assertEqual(d.read(self.root / "state.json"), prior)
                self.assertFalse(d.degradation(self.backend.current)[0])
            events.append(("traffic", active))
            traffic(active)

        def record_smoke():
            events.append(("smoke", d.degradation(self.backend.current)[0]))
            smoke()

        def late_failure(path, value):
            original_atomic(path, value)
            if path.name == "state.json":
                self.assertFalse(self.backend.active)
                events.append(("commit", d.degradation(value["current"])[0]))
                if d.degradation(value["current"])[0]:
                    raise OSError("state acknowledgement lost after durable write")

        self.backend.activate, self.backend.traffic, self.backend.smoke = (
            activate_paused,
            record_traffic,
            record_smoke,
        )
        with (
            patch.object(d, "atomic", side_effect=late_failure),
            self.assertRaises(OSError),
        ):
            self.opt_in()
        self.assertEqual(
            events,
            [
                ("smoke", False),
                ("traffic", False),
                ("activate", True),
                ("smoke", True),
                ("commit", True),
                ("activate", False),
                ("smoke", False),
                ("commit", False),
                ("traffic", True),
            ],
        )
        self.assertEqual(d.read(self.root / "state.json"), prior)
        self.assertFalse((self.root / "pending.json").exists())
        self.assertTrue(self.backend.active)

    def test_interrupted_recovery_stops_unexpectedly_running_producer_before_restore(
        self,
    ):
        d.transact(self.backend, "apply", manifest(1))
        prior = d.read(self.root / "state.json")
        d.atomic(
            self.root / "pending.json",
            {
                "before": prior["current"],
                "resume_traffic": True,
                "base_sha256": prior["base_sha256"],
                "state_before": prior,
            },
        )
        self.backend.current.update(
            allow_degradation=True, degradation_control_sha256=self.control_sha
        )
        self.backend.active = True
        self.backend.calls.clear()
        d.transact(self.backend, "rollback")
        self.assertEqual(
            [c for c in self.backend.calls if c[0] in ("traffic", "activate")],
            [
                ("traffic", False),
                ("activate", prior["current"]["image"]),
                ("traffic", True),
            ],
        )
        self.assertEqual(d.read(self.root / "state.json"), prior)

    def test_same_digest_write_failure_before_replace_restores_while_paused(self):
        d.transact(self.backend, "apply", manifest(1))
        prior = d.read(self.root / "state.json")
        atomic, activate, traffic = (
            d.atomic,
            self.backend.activate,
            self.backend.traffic,
        )
        modes = []

        def write(path, value):
            if path.name == "state.json" and d.degradation(value["current"])[0]:
                self.assertFalse(self.backend.active)
                raise OSError("write failed before replace")
            atomic(path, value)

        def restore(target):
            modes.append(d.degradation(target)[0])
            activate(target)

        def resume(active):
            if active:
                self.assertEqual(d.read(self.root / "state.json"), prior)
            traffic(active)

        self.backend.activate, self.backend.traffic = restore, resume
        with patch.object(d, "atomic", side_effect=write), self.assertRaises(OSError):
            self.opt_in()
        self.assertEqual(modes, [True, False])
        self.assertEqual(d.read(self.root / "state.json"), prior)
        self.assertTrue(self.backend.active)
        self.assertFalse((self.root / "pending.json").exists())

    def test_successful_same_digest_opt_in_commits_before_resume(self):
        d.transact(self.backend, "apply", manifest(1))
        traffic = self.backend.traffic

        def resume(active):
            if active:
                state = d.read(self.root / "state.json")
                self.assertTrue(state["current"]["allow_degradation"])
                self.assertEqual(
                    d.degradation(state["current"]), d.degradation(self.backend.current)
                )
            traffic(active)

        self.backend.traffic = resume
        self.opt_in()
        self.assertTrue(self.backend.active)

    def test_partial_producer_resume_is_stopped_again_before_automatic_rollback(self):
        d.transact(self.backend, "apply", manifest(1))
        prior = d.read(self.root / "state.json")
        traffic = self.backend.traffic
        failed = [False]
        self.backend.calls.clear()

        def partial_resume(active):
            traffic(active)
            if active and not failed[0]:
                failed[0] = True
                self.assertTrue(
                    d.read(self.root / "state.json")["current"]["allow_degradation"]
                )
                raise OSError("start acknowledgement lost")

        self.backend.traffic = partial_resume
        with self.assertRaises(OSError):
            self.opt_in()
        self.assertEqual(
            [c for c in self.backend.calls if c[0] == "traffic"],
            [
                ("traffic", False),
                ("traffic", True),
                ("traffic", False),
                ("traffic", True),
            ],
        )
        self.assertEqual(d.read(self.root / "state.json"), prior)
        self.assertFalse(d.degradation(self.backend.current)[0])
        self.assertTrue(self.backend.active)

    def test_pending_recovery_state_failure_retains_pause_until_replay_validates(self):
        d.transact(self.backend, "apply", manifest(1))
        prior = d.read(self.root / "state.json")
        d.atomic(
            self.root / "pending.json",
            {
                "before": prior["current"],
                "resume_traffic": True,
                "base_sha256": prior["base_sha256"],
                "state_before": prior,
            },
        )
        self.backend.current.update(
            allow_degradation=True, degradation_control_sha256=self.control_sha
        )
        self.backend.active = True
        atomic = d.atomic

        def late_restore_failure(path, value):
            atomic(path, value)
            if path.name == "state.json":
                self.assertFalse(self.backend.active)
                raise OSError("saved-state acknowledgement lost")

        with (
            patch.object(d, "atomic", side_effect=late_restore_failure),
            self.assertRaises(OSError),
        ):
            d.transact(self.backend, "rollback")
        self.assertFalse(self.backend.active)
        self.assertTrue((self.root / "pending.json").exists())
        d.transact(self.backend, "rollback")
        self.assertTrue(self.backend.active)
        self.assertFalse((self.root / "pending.json").exists())
        self.assertEqual(d.read(self.root / "state.json"), prior)

    def test_unconfirmed_producer_stop_blocks_all_recreation_and_retains_pending(self):
        d.transact(self.backend, "apply", manifest(1))
        self.backend.calls.clear()
        with (
            patch.object(self.backend, "traffic_stopped", return_value=False),
            self.assertRaisesRegex(ValueError, "stop not confirmed"),
        ):
            self.opt_in()
        self.assertFalse(any(c[0] == "activate" for c in self.backend.calls))
        self.assertTrue((self.root / "pending.json").exists())
        self.assertFalse(self.backend.active)

    def test_state_readback_must_match_and_bootstrap_removal_is_synced(self):
        path = self.root / "state.json"
        with (
            patch.object(
                d, "atomic", side_effect=lambda p, v: p.write_text('{"wrong":true}')
            ),
            self.assertRaisesRegex(ValueError, "commit not confirmed"),
        ):
            d.commit_state(path, {"expected": True})
        with (
            patch.object(
                d, "sync_directory", side_effect=OSError("directory sync failed")
            ),
            self.assertRaises(OSError),
        ):
            d.commit_state(path, None)
        self.assertFalse(path.exists())

    @patch.object(d, "command")
    def test_stopped_producer_requires_inactive_empty_unit_and_no_k6_container(
        self, command
    ):
        fields = {
            "Id": "aiops-traffic.service",
            "LoadState": "loaded",
            "ActiveState": "inactive",
            "SubState": "dead",
            "MainPID": "0",
            "ControlGroup": "",
        }
        text = lambda state: "\n".join(k + "=" + v for k, v in state.items())
        command.side_effect = [text(fields), ""]
        self.assertTrue(d.Docker().traffic_stopped())
        self.assertEqual(command.call_args_list[0].kwargs, {"timeout": 10})
        for names in ("aiops-k6-continuous", "aiops-k6-foreign"):
            command.side_effect = [text(fields), names]
            self.assertFalse(d.Docker().traffic_stopped())
        for change in (
            {"ActiveState": "active", "SubState": "running", "MainPID": "42"},
            {"ControlGroup": "/system.slice/aiops-traffic.service"},
            {"MainPID": "42"},
        ):
            command.side_effect = [text({**fields, **change})]
            self.assertFalse(d.Docker().traffic_stopped())
        for change in (
            {"LoadState": "not-found"},
            {"Id": "foreign.service"},
            {"ActiveState": "deactivating"},
        ):
            command.side_effect = [text({**fields, **change})]
            with self.assertRaisesRegex(ValueError, "state uncertain"):
                d.Docker().traffic_stopped()
        command.side_effect = ValueError("systemctl unavailable")
        with self.assertRaises(ValueError):
            d.Docker().traffic_stopped()

    def test_same_digest_opt_in_change_is_transactional_and_identical_retry_is_noop(
        self,
    ):
        d.transact(self.backend, "apply", manifest(1))
        mounts = self.backend.current["mounts"]
        self.backend.calls.clear()
        self.opt_in()
        state = d.read(self.root / "state.json")
        self.assertTrue(state["current"]["allow_degradation"])
        self.assertFalse(state["previous"]["allow_degradation"])
        self.assertTrue(any(c[0] == "activate" for c in self.backend.calls))
        before = (self.root / "state.json").read_bytes()
        self.backend.calls.clear()
        self.assertIn("Unchanged", self.opt_in())
        self.assertEqual((self.root / "state.json").read_bytes(), before)
        self.assertFalse(
            any(c[0] in ("activate", "traffic") for c in self.backend.calls)
        )
        d.transact(self.backend, "rollback")
        self.assertFalse(self.backend.current["allow_degradation"])
        self.assertEqual(self.backend.current["mounts"], mounts)

    def test_default_apply_disables_opt_in_and_nminus1_restores_enabled_configuration(
        self,
    ):
        self.opt_in()
        d.transact(self.backend, "apply", manifest(2))
        self.assertFalse(self.backend.current["allow_degradation"])
        self.assertNotIn("degradation_control_sha256", self.backend.current)
        d.transact(self.backend, "rollback")
        self.assertTrue(self.backend.current["allow_degradation"])
        self.assertEqual(
            self.backend.current["degradation_control_sha256"], self.control_sha
        )

    def test_invalid_or_unpinned_opt_in_never_changes_traffic_or_creates_pending(self):
        for enabled, fingerprint in [
            ("1", self.control_sha),
            (1, self.control_sha),
            (True, None),
            (True, "bad"),
            (False, self.control_sha),
        ]:
            with (
                self.subTest(enabled=enabled, fingerprint=fingerprint),
                self.assertRaises(ValueError),
            ):
                d.transact(self.backend, "apply", manifest(1), enabled, fingerprint)
            self.assertFalse((self.root / "pending.json").exists())
            self.assertTrue(self.backend.active)
            self.assertFalse(
                any(c[0] in ("activate", "traffic") for c in self.backend.calls)
            )

    def test_same_image_failed_activation_restores_opt_in_and_exact_previous_state(
        self,
    ):
        self.opt_in()
        state = (self.root / "state.json").read_bytes()
        activate = self.backend.activate

        def fail_disabled(target):
            activate(target)
            if not target.get("allow_degradation", False):
                self.backend.failures = 1

        self.backend.activate = fail_disabled
        with self.assertRaisesRegex(ValueError, "smoke"):
            d.transact(self.backend, "apply", manifest(1))
        self.assertTrue(self.backend.current["allow_degradation"])
        self.assertTrue(self.backend.active)
        self.assertEqual((self.root / "state.json").read_bytes(), state)
        self.assertFalse((self.root / "pending.json").exists())

    def test_interrupted_opt_in_restores_legacy_image_only_state_without_new_input(
        self,
    ):
        d.transact(self.backend, "apply", manifest(1))
        state = d.read(self.root / "state.json")
        state["current"].pop("allow_degradation")
        d.atomic(self.root / "state.json", state)
        d.atomic(
            self.root / "pending.json",
            {
                "before": state["current"],
                "resume_traffic": True,
                "base_sha256": state["base_sha256"],
                "state_before": state,
            },
        )
        self.backend.current.update(
            allow_degradation=True, degradation_control_sha256=self.control_sha
        )
        self.backend.active = False
        d.transact(self.backend, "rollback")
        self.assertFalse(d.degradation(self.backend.current)[0])
        self.assertEqual(d.read(self.root / "state.json"), state)
        self.assertTrue(self.backend.active)
        self.assertFalse((self.root / "pending.json").exists())

    def test_failed_opt_in_restore_retains_pending_until_explicit_recovery(self):
        d.transact(self.backend, "apply", manifest(1))
        activate = self.backend.activate

        def broken(target):
            activate(target)
            self.backend.failures = 1

        self.backend.activate = broken
        with self.assertRaises(ValueError):
            self.opt_in()
        self.assertTrue((self.root / "pending.json").exists())
        self.assertFalse(self.backend.active)
        self.backend.activate = activate
        self.backend.failures = 0
        d.transact(self.backend, "rollback")
        self.assertFalse(self.backend.current["allow_degradation"])
        self.assertTrue(self.backend.active)

    def test_rollback_rejects_new_opt_in_instead_of_reinterpreting_saved_state(self):
        self.opt_in()
        with self.assertRaisesRegex(ValueError, "recorded configuration"):
            d.transact(
                self.backend,
                "rollback",
                allow_degradation=True,
                degradation_control_sha256=self.control_sha,
            )

    def test_missing_image_capability_fails_before_traffic_or_pending_mutation(self):
        image = self.backend.image

        def unsupported(target, pull=False):
            if d.degradation(target)[0]:
                raise ValueError("reviewed control unavailable")
            return image(target, pull)

        self.backend.image = unsupported
        with self.assertRaisesRegex(ValueError, "control unavailable"):
            self.opt_in()
        self.assertTrue(self.backend.active)
        self.assertFalse((self.root / "pending.json").exists())
        self.assertFalse(
            any(c[0] in ("activate", "traffic") for c in self.backend.calls)
        )

    def test_interrupted_disable_restores_recorded_enabled_control_fingerprint(self):
        self.opt_in()
        state = d.read(self.root / "state.json")
        d.atomic(
            self.root / "pending.json",
            {
                "before": state["current"],
                "resume_traffic": False,
                "base_sha256": state["base_sha256"],
                "state_before": state,
            },
        )
        self.backend.current = {
            "image": manifest(2)["image"],
            "mounts": state["current"]["mounts"],
        }
        self.backend.active = False
        d.transact(self.backend, "rollback")
        self.assertEqual(d.degradation(self.backend.current), (True, self.control_sha))
        self.assertEqual(d.read(self.root / "state.json"), state)
        self.assertFalse(self.backend.active)

    def test_runtime_opt_in_drift_rejected_even_when_image_and_mounts_match(self):
        self.opt_in()
        descriptor = copy.deepcopy(self.backend.current)
        self.backend.current.pop("degradation_control_sha256")
        self.backend.current["allow_degradation"] = False
        with self.assertRaisesRegex(ValueError, "configuration differs"):
            d.verify(self.backend, descriptor)

    @patch.object(d, "command")
    def test_active_override_explicitly_sets_enabled_or_disabled_for_legacy_rollback(
        self, command
    ):
        for descriptor, value in [
            ({"image": manifest(1)["image"]}, "0"),
            (
                {
                    "image": manifest(1)["image"],
                    "allow_degradation": True,
                    "degradation_control_sha256": self.control_sha,
                },
                "1",
            ),
        ]:
            with self.subTest(value=value):
                d.Docker().activate(descriptor)
                self.assertEqual(
                    d.read(self.root / "active.json"),
                    {
                        "services": {
                            "lab-api": {
                                "image": descriptor["image"],
                                "environment": {d.DEGRADATION_ENV: value},
                            }
                        }
                    },
                )
                self.assertIn("--no-build", command.call_args.args)
                self.assertIn("--no-deps", command.call_args.args)

    @patch.object(d, "command")
    def test_image_opt_in_checks_reviewed_code_as_bounded_nonroot_status_only(
        self, command
    ):
        target = {
            "image": manifest(1)["image"],
            "release": manifest(1),
            "allow_degradation": True,
            "degradation_control_sha256": self.control_sha,
        }
        metadata = {
            "RepoDigests": [target["image"]],
            "Os": "linux",
            "Architecture": "amd64",
            "Id": "local-id",
            "Config": {
                "User": "65534:65534",
                "Labels": {"org.opencontainers.image.revision": "1" * 40},
            },
        }
        for status in [
            {"enabled": True, "active": False, "state": None},
            {"enabled": False, "active": False, "state": None},
            {"enabled": True, "active": True, "state": {}},
            {"enabled": True, "active": False, "state": {}},
        ]:
            command.reset_mock()
            command.side_effect = [json.dumps([metadata]), json.dumps(status)]
            if status == {"enabled": True, "active": False, "state": None}:
                self.assertEqual(d.Docker().image(target), "local-id")
            else:
                with self.assertRaisesRegex(ValueError, "enabled and idle"):
                    d.Docker().image(target)
            args = command.call_args.args
            self.assertEqual(args[:2], ("docker", "run"))
            for flag in [
                "--pull=never",
                "--network=none",
                "--read-only",
                "--cap-drop=ALL",
                "--user=65534:65534",
                "--memory=64m",
                "--pids-limit=32",
            ]:
                self.assertIn(flag, args)
            self.assertIn("AIOPS_ALLOW_DEGRADATION=1", args)
            self.assertIn(self.control_sha, args[-1])
            self.assertIn("m.status()", args[-1])
            self.assertNotIn("m.control(", args[-1])
            self.assertNotIn("--mount", args)

    @patch.object(d, "command")
    def test_snapshot_captures_only_opt_in_and_rejects_active_or_unknown_gate(
        self, command
    ):
        info = {
            "Config": {
                "User": "65534:65534",
                "Labels": {
                    "com.docker.compose.project": "aiops-s3",
                    "com.docker.compose.service": "lab-api",
                },
                "Env": ["PRIVATE=fixture-do-not-copy", "AIOPS_ALLOW_DEGRADATION=1"],
            },
            "Image": "sha256:" + "a" * 64,
            "State": {"Running": True},
            "Mounts": [],
        }
        idle = {"enabled": True, "active": False, "state": None}
        command.side_effect = [json.dumps([info]), json.dumps(idle), self.control_sha]
        result = d.Docker().snapshot()
        self.assertTrue(result["allow_degradation"])
        self.assertEqual(result["degradation_control_sha256"], self.control_sha)
        self.assertNotIn("fixture-do-not-copy", json.dumps(result))
        for state in [
            {"enabled": True, "active": True, "state": {}},
            {"enabled": True, "active": False, "state": {}},
            {},
        ]:
            command.side_effect = [json.dumps([info]), json.dumps(state)]
            with self.assertRaises(ValueError):
                d.Docker().snapshot()
        for env in [[], ["AIOPS_ALLOW_DEGRADATION=0"]]:
            info["Config"]["Env"] = env
            command.reset_mock()
            command.side_effect = [json.dumps([info])]
            self.assertFalse(d.Docker().snapshot()["allow_degradation"])
            self.assertEqual(command.call_count, 1)  # Old images need no fault.py.
        for env in [
            ["AIOPS_ALLOW_DEGRADATION=yes"],
            ["AIOPS_ALLOW_DEGRADATION=1", "AIOPS_ALLOW_DEGRADATION=0"],
        ]:
            info["Config"]["Env"] = env
            command.side_effect = [json.dumps([info])]
            with self.assertRaisesRegex(ValueError, "Ambiguous"):
                d.Docker().snapshot()

    @patch.object(d, "command")
    def test_opt_in_rejects_root_or_foreign_application_uid_before_control_execution(
        self, command
    ):
        target = {
            "image": manifest(1)["image"],
            "release": manifest(1),
            "allow_degradation": True,
            "degradation_control_sha256": self.control_sha,
        }
        info = {
            "RepoDigests": [target["image"]],
            "Os": "linux",
            "Architecture": "amd64",
            "Id": "local-id",
            "Image": "local-id",
            "State": {"Running": True},
            "Mounts": [],
            "Config": {
                "Labels": {
                    "org.opencontainers.image.revision": "1" * 40,
                    "com.docker.compose.project": "aiops-s3",
                    "com.docker.compose.service": "lab-api",
                },
                "Env": ["AIOPS_ALLOW_DEGRADATION=1"],
            },
        }
        for user in (None, "0", "root", "10001:10001"):
            info["Config"]["User"] = user
            for inspect in (lambda: d.Docker().image(target), d.Docker().snapshot):
                with (
                    self.subTest(user=user),
                    self.assertRaisesRegex(ValueError, "UID65534"),
                ):
                    command.reset_mock()
                    command.return_value = json.dumps([info])
                    inspect()
                self.assertEqual(command.call_count, 1)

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
