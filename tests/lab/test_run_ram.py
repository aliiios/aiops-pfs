"""Exercise a temporary runner copy with inert inputs and simulated host services."""

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


RUNNER = Path(__file__).resolve().parents[2] / "lab/scenarios/run-ram.sh"

STUB = r"""#!/bin/bash
set -eu
cmd=${0##*/}
echo "$cmd $*" >> "$D/calls"
case "$cmd" in
    hostname) echo node2 ;;
    mountpoint|sleep|systemctl) : ;;
    flock) [[ $CASE != locked ]] ;;
    curl) [[ $CASE != unhealthy || ! -e $D/injected ]] ;;
    docker)
    case "$1" in
        image) echo sha256:k6 ;;
        network|logs) : ;;
        inspect)
        case "$3" in
            *NanoCpus*) echo 'true 1000000000 268435456 536870912' ;;
            *RestartCount*) echo "cid 42 $(if [[ -f $D/restarted ]]; then echo new; else echo old; fi) 0 false" ;;
            *Running*) echo true ;;
            *Image*) echo sha256:app ;;
            *) echo cid ;;
            esac ;;
            ps) if [[ -e $D/name ]]; then cat "$D/name"; fi ;;
            run) echo "$5" > "$D/name"; [[ "$*" == *AIOPS_DURATION=1020s* ]] || exit 99 ;;
            exec)
            [[ "$*" == *"--duration 300 --allocation-mib 180 --cutoff-mib 230"* ]] || exit 99
            touch "$D/injected"
            echo '2026-12-24T12:00:10Z Holding allocation for 300 seconds'
            case "$CASE" in
                timeout|restart_failure) exit 124 ;;
                abort) echo '2026-12-24T12:00:12Z RAM pressure cleanup complete'; exit 1 ;;
                oom) printf 'max 0\noom 1\noom_kill 0\n' > "$D/cg/lab/memory.events" ;;
                swap) echo 4096 > "$D/cg/lab/memory.swap.current" ;;
                high) echo 180000000 > "$D/cg/lab/memory.current" ;;
            esac
            echo '2026-12-24T12:05:10Z RAM holding finished'
            echo '2026-12-24T12:05:11Z RAM pressure cleanup complete'
            echo '2026-12-24T12:05:11Z RAM pressure finished' ;;
            restart) [[ $CASE != restart_failure ]] || exit 1; touch "$D/restarted" ;;
            rm) [[ $CASE != rm_failure ]] ;;
            wait) if [[ $CASE == k6_failure ]]; then echo 1; else echo 0; fi ;;
            *) exit 99 ;;
            esac ;;
            *) exit 99 ;;
        esac
"""


class TestRamRunner(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = root
        # No fallback to the host PATH, even if a service stub is missing.
        tools = root / "bin"
        tools.mkdir()
        for name in "bash awk cat cp date dirname grep mkdir mv sha256sum timeout touch".split():
            (tools / name).symlink_to(shutil.which(name))
        (tools / "python3").symlink_to(sys.executable)
        for name in "hostname mountpoint flock docker systemctl curl sleep".split():
            command = tools / name
            command.write_text(STUB)
            command.chmod(0o755)

        for name in ("scenarios/ram_pressure.py", "k6/experiment.js"):
            path = root / name
            path.parent.mkdir()
            path.write_text("INERT MOCK INPUT")
        self.runner = root / "scenarios/run-ram.sh"
        source = RUNNER.read_text()
        for original, replacement in (
            ("/srv/aiops", root), ("/run/lock", root),
            ("/proc/{pid}", root / "{pid}"), ("/sys/fs/cgroup", root / "cg"),
        ):
            self.assertIn(original, source)
            source = source.replace(original, str(replacement))
        self.runner.write_text(source)

        (root / "42").mkdir()
        (root / "42/cgroup").write_text("0::/lab")
        cg = root / "cg/lab"
        cg.mkdir(parents=True)
        for key, value in {
            "current": 14000000, "max": 268435456, "peak": 24000000,
            "swap.current": 0, "swap.max": 268435456,
            "events": "max 0\noom 0\noom_kill 0\n",
            "swap.events": "high 0\nmax 0\nfail 0\n",
        }.items():
            (cg / f"memory.{key}").write_text(str(value))

    def simulate(self, case):
        result = subprocess.run(
            ["bash", str(self.runner)], cwd=self.root, timeout=10,
            capture_output=True, text=True,
            env={"D": str(self.root), "CASE": case, "PATH": str(self.root / "bin")},
        )
        self.calls = (self.root / "calls").read_text()
        self.assertEqual(result.returncode == 0, case == "success", result.stderr)
        return result

    def check_run(self, case, *, resume=True, restart=False):
        result = self.simulate(case)
        run, = (self.root / "data/runs").iterdir()

        def read(name):
            return json.loads((run / name).read_text())

        def digest(name):
            return hashlib.sha256((run / name).read_bytes()).hexdigest()

        start = read("run.started.ndjson")
        finish = read("run.finished.ndjson")
        self.assertEqual(start["scenario"], "ram_pressure")
        self.assertEqual(start["run_id"], finish["run_id"])
        self.assertEqual(finish["exit_code"], result.returncode)
        status = "completed" if case == "success" else "failed_or_interrupted"
        self.assertEqual(finish["status"], status)
        self.assertFalse(list(run.glob("*.tmp")))
        self.assertEqual(start["config_hash"], digest("config.json"))
        config = read("config.json")
        for key, name in (("stress", "ram_pressure.py"), ("traffic", "experiment.js"),
                          ("runner", "run-ram.sh")):
            self.assertEqual(config[f"{key}_script_sha256"], digest(name))
        self.assertEqual(read("memory-before.json")["restart_count"], 0)
        self.assertIn("memory.events", read("memory-after.json"))
        self.assertIn("systemctl stop aiops-traffic.service", self.calls)
        self.assertIn("docker rm -f", self.calls)
        self.assertEqual("systemctl start " in self.calls, resume)
        self.assertEqual("docker restart " in self.calls, restart)
        timeline = (run / "timeline.ndjson").read_text().splitlines()
        events = {e["event"]: e["timestamp_utc"] for e in map(json.loads, timeline)}
        self.assertEqual(events["fault_started"], "2026-12-24T12:00:10Z")
        if restart or case == "abort":
            self.assertNotIn("fault_finished", events)
            self.assertIn("pressure_interrupted", events)
        else:
            self.assertEqual(events["fault_finished"], "2026-12-24T12:05:10Z")
        self.assertIn("healthy_generator_resumed" if resume else
                      "healthy_generator_resume_failed", events)
        return events

    def test_success(self):
        events = self.check_run("success")
        self.assertIn("experiment_finished", events)

    def test_exclusive_lock(self):
        self.simulate("locked")
        self.assertNotIn("systemctl", self.calls)
        self.assertNotIn("docker", self.calls)
        self.assertFalse((self.root / "data").exists())

    def test_python_abort_with_cleanup(self):
        self.check_run("abort")

    def test_timeout_requires_restart(self):
        events = self.check_run("timeout", restart=True)
        self.assertIn("lab_container_restarted", events)

    def test_restart_failure(self):
        events = self.check_run("restart_failure", restart=True, resume=False)
        self.assertIn("emergency_recovery_failed", events)

    def test_swap_in_use(self):
        self.assertIn("memory_check_failed", self.check_run("swap", resume=False))

    def test_residual_memory(self):
        self.assertIn("memory_check_failed", self.check_run("high", resume=False))

    def test_oom_event(self):
        self.assertIn("memory_check_failed", self.check_run("oom"))

    def test_unhealthy_application(self):
        self.check_run("unhealthy", resume=False)

    def test_k6_removal_failure(self):
        self.check_run("rm_failure", resume=False)

    def test_k6_nonzero_exit(self):
        self.check_run("k6_failure")


if __name__ == "__main__":
    unittest.main()
