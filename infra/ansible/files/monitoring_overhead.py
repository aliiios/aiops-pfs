"""Read-only cgroup observations; no causal overhead claim without a baseline."""

import argparse
import datetime
import json
import os
import subprocess
import time
from pathlib import Path

MONITORING = (
    "aiops-s1-prometheus-1",
    "aiops-s1-blackbox-1",
    "aiops-exporters-node-exporter-1",
    "aiops-exporters-cadvisor-1",
)


def _read_container(name):
    result = subprocess.run(
        ["docker", "inspect", name],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if result.returncode:
        return None
    info = json.loads(result.stdout)[0]
    if not info["State"]["Running"]:
        return None
    pid = info["State"]["Pid"]
    groups = Path(f"/proc/{pid}/cgroup").read_text().splitlines()
    group = next(row[3:] for row in groups if row.startswith("0::"))
    base = Path("/sys/fs/cgroup") / group.lstrip("/")
    cpu = dict(line.split() for line in (base / "cpu.stat").read_text().splitlines())
    memory = int((base / "memory.current").read_text())
    memory_stat = dict(
        line.split() for line in (base / "memory.stat").read_text().splitlines()
    )
    return {
        "container_id": info["Id"],
        "started_at": info["State"]["StartedAt"],
        "usage_usec": int(cpu["usage_usec"]),
        "sample_monotonic_s": time.monotonic(),
        "working_set_bytes": max(0, memory - int(memory_stat.get("inactive_file", 0))),
    }


def read_container(name):
    try:
        return _read_container(name)
    except (OSError, ValueError, StopIteration, subprocess.TimeoutExpired):
        return None


def interval(before, after, elapsed, logical_cpus, memory_bytes):
    if not before or not after:
        return {"valid": False, "reason": "missing_or_stopped_container"}
    if any(before[k] != after[k] for k in ("container_id", "started_at")):
        return {"valid": False, "reason": "container_changed"}
    delta = after["usage_usec"] - before["usage_usec"]
    if "sample_monotonic_s" in before and "sample_monotonic_s" in after:
        elapsed = after["sample_monotonic_s"] - before["sample_monotonic_s"]
    if delta < 0 or elapsed <= 0:
        return {"valid": False, "reason": "counter_reset_or_invalid_clock"}
    cores = delta / (elapsed * 1_000_000)
    return {
        "valid": True,
        "elapsed_s": elapsed,
        "cpu_cores": cores,
        "host_cpu_capacity_pct": 100 * cores / logical_cpus,
        "working_set_bytes": after["working_set_bytes"],
        "host_memory_pct": 100 * after["working_set_bytes"] / memory_bytes,
    }


def measure(seconds=30):
    if not 1 <= seconds <= 60:
        raise ValueError("Measurement duration must be 1..60 seconds")
    mem = next(
        int(line.split()[1]) * 1024
        for line in Path("/proc/meminfo").read_text().splitlines()
        if line.startswith("MemTotal:")
    )
    names = MONITORING + ("aiops-m2-s1-etl-1",)
    start = datetime.datetime.now(datetime.UTC).isoformat()
    before = {n: read_container(n) for n in names}
    begin = time.monotonic()
    time.sleep(seconds)
    after = {n: read_container(n) for n in names}
    elapsed = time.monotonic() - begin
    observations = {
        n: interval(before[n], after[n], elapsed, os.cpu_count(), mem) for n in names
    }
    host = os.uname().nodename.split(".")[0]
    expected = MONITORING if host == "node0" else MONITORING[2:]
    valid = [observations[n] for n in expected if observations[n]["valid"]]
    return {
        "start_utc": start,
        "end_utc": datetime.datetime.now(datetime.UTC).isoformat(),
        "host": host,
        "elapsed_s": elapsed,
        "logical_cpus": os.cpu_count(),
        "host_memory_bytes": mem,
        "before": before,
        "after": after,
        "observations": observations,
        "monitoring_observed_cpu_capacity_pct": sum(
            v["host_cpu_capacity_pct"] for v in valid
        ),
        "monitoring_observed_memory_pct": sum(v["host_memory_pct"] for v in valid),
        "observed_monitoring_components": [
            n for n in expected if observations[n]["valid"]
        ],
        "missing_or_invalid_monitoring_components": [
            n for n in expected if not observations[n]["valid"]
        ],
        "scope": "Present monitoring containers only; ETL reported separately. Missing containers are not zero.",
        "limitation": "One bounded observation under current workload; no unmonitored baseline or causal overhead estimate.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=30)
    print(json.dumps(measure(parser.parse_args().seconds), indent=2))
