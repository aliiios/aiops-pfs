"""Offline recovery policy tests. Never connects to a daemon or live target."""

import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from infra.ansible.files import monitoring_overhead as o
from infra.ansible.files import monitoring_recovery as r


def container(name):
    mounts = []
    if name == "monitor":
        mounts = [
            {
                "Type": "volume",
                "Name": r.CLONE + "_data",
                "Destination": "/prometheus",
                "RW": True,
            },
            {
                "Type": "bind",
                "Source": str(r.ROOT / "prometheus.yml"),
                "Destination": "/etc/prometheus/prometheus.yml",
                "RW": False,
            },
        ]
    return {
        "Id": name,
        "Image": "sha256:test",
        "State": {"Running": True, "StartedAt": "before"},
        "Config": {"Labels": {"com.docker.compose.project": r.CLONE}},
        "HostConfig": {
            "Privileged": False,
            "Memory": 64 * 2**20,
            "NanoCpus": 250_000_000,
            "PortBindings": {},
            "NetworkMode": r.CLONE + "_isolated",
        },
        "NetworkSettings": {"Networks": {r.CLONE + "_isolated": {}}},
        "Mounts": mounts,
    }


class IsolationTests(unittest.TestCase):
    def test_real_shared_lock_rejects_overlap_and_symlink(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(r, "LOCK", Path(tmp) / "scenario.lock"),
        ):
            with r.locked(), self.assertRaises(BlockingIOError), r.locked():
                self.fail("overlapping recovery")
            r.LOCK.unlink()
            r.LOCK.symlink_to(Path(tmp) / "target")
            with self.assertRaises(OSError), r.locked():
                self.fail("followed symlink")

    def setUp(self):
        self.infos = [container("monitor"), container("exporter")]
        self.network = {"Name": r.CLONE + "_isolated", "Internal": True}
        self.volume = {"Name": r.CLONE + "_data", "Labels": {"purpose": r.CLONE}}

    def test_only_bounded_disposable_clone_is_accepted(self):
        r.clone_guard(self.infos, self.network, self.volume)
        for key, value in [
            ("Privileged", True),
            ("PidMode", "host"),
            ("Memory", 0),
            ("NanoCpus", 0),
            ("NetworkMode", "host"),
            ("PortBindings", {"9090/tcp": [{}]}),
        ]:
            with (
                patch.dict(self.infos[0]["HostConfig"], {key: value}),
                self.assertRaises(ValueError),
            ):
                r.clone_guard(self.infos, self.network, self.volume)

    def test_production_network_volume_and_bind_are_rejected(self):
        for network, volume in [
            (dict(self.network, Internal=False), self.volume),
            (self.network, dict(self.volume, Name="aiops-s1_prometheus_data")),
        ]:
            with self.assertRaises(ValueError):
                r.clone_guard(self.infos, network, volume)
        self.infos[0]["Mounts"][0]["Name"] = "aiops-s1_prometheus_data"
        with self.assertRaises(ValueError):
            r.clone_guard(self.infos, self.network, self.volume)

    def test_foreign_container_project_and_extra_network_are_rejected(self):
        self.infos[1]["Config"]["Labels"]["com.docker.compose.project"] = "aiops-s3"
        with self.assertRaises(ValueError):
            r.clone_guard(self.infos, self.network, self.volume)
        self.infos[1] = container("exporter")
        self.infos[1]["NetworkSettings"]["Networks"]["aiops-s1_default"] = {}
        with self.assertRaises(ValueError):
            r.clone_guard(self.infos, self.network, self.volume)

    @patch.object(r, "run")
    def test_mutating_actions_are_denied_before_any_command(self, run):
        for action in [
            "exporter-restart",
            "clone-monitor-failure",
            "clone-network-negative",
            "clone-rollback",
        ]:
            with self.assertRaises(ValueError):
                r.execute(action, approved=False)
        run.assert_not_called()

    def test_container_image_and_volume_identity_are_preserved(self):
        before = r.identity(self.infos[0])
        self.infos[0]["State"]["StartedAt"] = "after"
        r.stable(before, r.identity(self.infos[0]))
        for key in ["id", "image", "mounts"]:
            bad = copy.deepcopy(before)
            bad[key] = None
            with self.assertRaises(ValueError):
                r.stable(before, bad)


class CloneRestoreTests(unittest.TestCase):
    @patch.object(r.socket, "gethostname", return_value="node2")
    @patch.object(r, "inspect")
    @patch.object(r, "run")
    @patch.object(r, "urlopen")
    def test_exporter_restart_failure_starts_only_original_container(
        self, urlopen, run, inspect, host
    ):
        original = container("exporter")
        original["Config"]["Labels"]["com.docker.compose.project"] = "aiops-exporters"
        inspect.return_value = original
        response = urlopen.return_value.__enter__.return_value
        response.status = 200
        response.read.return_value = b"node_cpu_seconds_total 1"
        run.side_effect = [ValueError("restart failed"), ""]
        with self.assertRaisesRegex(ValueError, "restart failed"):
            r.exporter("exporter-restart", "node-exporter")
        self.assertEqual(
            run.call_args.args, ("docker", "start", "aiops-exporters-node-exporter-1")
        )

    @patch.object(r.socket, "gethostname", return_value="node2")
    @patch.object(r.time, "sleep")
    @patch.object(r, "run")
    @patch.object(r, "inspect")
    def test_fault_restores_same_clone_and_volume(self, inspect, run, sleep, hostname):
        import json

        monitor, exporter = container("monitor"), container("exporter")
        network = {"Name": r.CLONE + "_isolated", "Internal": True}
        volume = {"Name": r.CLONE + "_data", "Labels": {"purpose": r.CLONE}}
        state = {"up": "1", "fresh": True}
        inspect.side_effect = lambda name: (
            monitor if name.endswith("monitor-1") else exporter
        )

        def command(*args):
            if args[1:3] == ("network", "inspect"):
                return json.dumps([network])
            if args[1:3] == ("volume", "inspect"):
                return json.dumps([volume])
            if args[1:3] == ("network", "disconnect"):
                exporter["NetworkSettings"]["Networks"] = {}
                state["up"] = "0"
            if args[1:3] == ("network", "connect"):
                self.assertIn("--alias", args)
                self.assertIn("exporter", args)
                exporter["NetworkSettings"]["Networks"] = {network["Name"]: {}}
            if args[1] == "stop":
                monitor["State"]["Running"] = False
            if args[1] == "start":
                monitor["State"]["Running"] = True
                state["up"] = "1"
            if args[1] == "exec":
                if "timestamp(" in args[-1]:
                    samples = (
                        [
                            {
                                "value": [
                                    0,
                                    str(r.time.time() + 1) if state["fresh"] else "1",
                                ]
                            }
                        ]
                        if state["up"] == "1"
                        else []
                    )
                    return json.dumps({"data": {"result": samples}})
                return json.dumps({"data": {"result": [{"value": [0, state["up"]]}]}})
            return ""

        run.side_effect = command
        for action in [
            "clone-monitor-failure",
            "clone-network-negative",
            "clone-rollback",
        ]:
            r.clone(action, 5)
            self.assertTrue(monitor["State"]["Running"])
            self.assertIn(network["Name"], exporter["NetworkSettings"]["Networks"])
        state["fresh"] = False
        with self.assertRaisesRegex(ValueError, "timed out"):
            r.clone("clone-rollback", 5)
        state["fresh"] = True
        with (
            patch.object(r.time, "sleep", side_effect=RuntimeError("interrupted")),
            self.assertRaisesRegex(RuntimeError, "interrupted"),
        ):
            r.clone("clone-network-negative", 5)
        self.assertTrue(monitor["State"]["Running"])
        self.assertIn(network["Name"], exporter["NetworkSettings"]["Networks"])
        for call in run.call_args_list:
            self.assertFalse(
                any(x in call.args for x in ["rm", "down", "prune", "--volumes"])
            )

    @patch.object(r.socket, "gethostname", return_value="node0")
    @patch.object(r, "run")
    def test_clone_never_runs_on_central(self, run, hostname):
        with self.assertRaises(ValueError):
            r.clone("clone-monitor-failure", 10)
        run.assert_not_called()


class OverheadTests(unittest.TestCase):
    def test_cpu_normalization_and_memory_units(self):
        before = {
            "container_id": "x",
            "started_at": "t",
            "usage_usec": 0,
            "working_set_bytes": 100,
        }
        after = dict(before, usage_usec=1_000_000, working_set_bytes=200)
        x = o.interval(before, after, 10, 4, 1000)
        self.assertAlmostEqual(x["cpu_cores"], 0.1)
        self.assertAlmostEqual(x["host_cpu_capacity_pct"], 2.5)
        self.assertEqual(x["host_memory_pct"], 20)

    def test_missing_reset_and_recreated_samples_are_not_zero(self):
        a = {
            "container_id": "x",
            "started_at": "t",
            "usage_usec": 5,
            "working_set_bytes": 100,
        }
        for b in [None, dict(a, container_id="new"), dict(a, usage_usec=0)]:
            x = o.interval(a, b, 10, 4, 1000)
            self.assertFalse(x["valid"])
            self.assertNotIn("cpu_cores", x)

    def test_duration_is_bounded_before_inspection(self):
        with patch.object(o, "read_container") as read:
            for seconds in [0, 61]:
                with self.assertRaises(ValueError):
                    o.measure(seconds)
            read.assert_not_called()
