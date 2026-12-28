"""Explicitly gated exporter and disposable-clone recovery procedures."""

import argparse
import datetime
import fcntl
import json
import os
import signal
import socket
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.request import urlopen

CLONE = "aiops-recovery-clone"
ROOT = Path("/srv/aiops/recovery-clone")
LOCK = Path("/run/lock/aiops-lab-scenario.lock")
EXPORTERS = {
    "node-exporter": (
        "aiops-exporters-node-exporter-1",
        9100,
        "node_cpu_seconds_total",
    ),
    "cadvisor": (
        "aiops-exporters-cadvisor-1",
        8080,
        "container_cpu_usage_seconds_total",
    ),
}


def run(*args):
    p = subprocess.run(args, capture_output=True, text=True, timeout=30, check=False)
    if p.returncode:
        raise ValueError("Recovery command failed; inspect trusted local runtime")
    return p.stdout.strip()


def inspect(name):
    return json.loads(run("docker", "inspect", name))[0]


def identity(info):
    return {
        "id": info["Id"],
        "image": info["Image"],
        "started_at": info["State"]["StartedAt"],
        "mounts": sorted(
            (m["Type"], m.get("Name") or m["Source"], m["Destination"], m["RW"])
            for m in info["Mounts"]
        ),
    }


def stable(before, after):
    if any(before[k] != after[k] for k in ("id", "image", "mounts")):
        raise ValueError("Container/image/volume drift")


@contextmanager
def locked():
    fd = os.open(LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def wait_for(check):
    for _ in range(15):
        try:
            if check():
                return
        except (OSError, ValueError):
            pass
        time.sleep(2)
    raise ValueError("Recovery validation timed out")


def exporter(action, service):
    name, port, marker = EXPORTERS[service]
    host = socket.gethostname().split(".")[0]
    if host not in ("node0", "node1", "node2"):
        raise ValueError("Unknown inventory host")
    before = identity(inspect(name))

    def ready():
        with urlopen(
            f"http://10.10.1.{int(host[-1]) + 1}:{port}/metrics", timeout=3
        ) as response:
            return (
                response.status == 200
                and marker in response.read(16 * 1024 * 1024).decode()
            )

    if action == "audit":
        return {"before": before, "endpoint_ready": ready()}
    if (
        inspect(name)["Config"].get("Labels", {}).get("com.docker.compose.project")
        != "aiops-exporters"
    ):
        raise ValueError("Unexpected exporter ownership")
    try:
        run("docker", "restart", "--time", "10", name)
        wait_for(ready)
        after = identity(inspect(name))
        stable(before, after)
        return {"before": before, "after": after, "endpoint_ready": True}
    except BaseException:
        # Restore the same cached container only; never recreate or delete volumes.
        run("docker", "start", name)
        wait_for(ready)
        stable(before, identity(inspect(name)))
        raise


def clone_guard(infos, network, volume):
    if not network["Internal"] or network["Name"] != CLONE + "_isolated":
        raise ValueError("Clone network is not isolated")
    if (
        volume["Name"] != CLONE + "_data"
        or (volume.get("Labels") or {}).get("purpose") != CLONE
    ):
        raise ValueError("Clone volume is not disposable")
    for info in infos:
        labels = info["Config"].get("Labels") or {}
        h = info["HostConfig"]
        if (
            labels.get("com.docker.compose.project") != CLONE
            or h["Privileged"]
            or h.get("PidMode") == "host"
            or h.get("Devices")
            or h.get("PortBindings")
            or h["NetworkMode"] == "host"
            or set(info["NetworkSettings"]["Networks"]) - {CLONE + "_isolated"}
        ):
            raise ValueError("Unsafe clone container")
        if not 0 < h["Memory"] <= 256 * 2**20 or not 0 < h["NanoCpus"] <= 1_000_000_000:
            raise ValueError("Unbounded clone resources")
        for m in info["Mounts"]:
            valid = (
                m["Type"] == "volume"
                and m.get("Name") == volume["Name"]
                and m["Destination"] == "/prometheus"
            ) or (
                m["Type"] == "bind"
                and m["Source"] == str(ROOT / "prometheus.yml")
                and m["Destination"] == "/etc/prometheus/prometheus.yml"
                and not m["RW"]
            )
            if not valid:
                raise ValueError("Clone contains non-disposable storage")


def clone(action, seconds):
    if socket.gethostname().split(".")[0] != "node2" or not 5 <= seconds <= 60:
        raise ValueError("Clone requires node2 and duration 5..60 seconds")
    monitor, target = CLONE + "-monitor-1", CLONE + "-exporter-1"
    network = json.loads(run("docker", "network", "inspect", CLONE + "_isolated"))[0]
    volume = json.loads(run("docker", "volume", "inspect", CLONE + "_data"))[0]
    infos = [inspect(monitor), inspect(target)]
    clone_guard(infos, network, volume)
    before = [identity(i) for i in infos]
    events = {}

    def state():
        raw = run(
            "docker",
            "exec",
            monitor,
            "wget",
            "-T",
            "3",
            "-qO-",
            "http://127.0.0.1:9090/api/v1/query?query=up%7Bjob%3D%22clone-exporter%22%7D",
        )
        result = json.loads(raw)["data"]["result"]
        return result[0]["value"][1] if len(result) == 1 else None

    def fresh_after(epoch):
        raw = run(
            "docker",
            "exec",
            monitor,
            "wget",
            "-T",
            "3",
            "-qO-",
            "http://127.0.0.1:9090/api/v1/query?query=timestamp(up%7Bjob%3D%22clone-exporter%22%7D%3D%3D1)",
        )
        result = json.loads(raw)["data"]["result"]
        return len(result) == 1 and float(result[0]["value"][1]) > epoch

    # Restore connectivity/container state without deleting the clone's data.
    def restore():
        epoch, began = time.time(), time.monotonic()
        events["restore_started_utc"] = datetime.datetime.now(datetime.UTC).isoformat()
        current = inspect(target)["NetworkSettings"]["Networks"]
        if network["Name"] not in current:
            run(
                "docker",
                "network",
                "connect",
                "--alias",
                "exporter",
                network["Name"],
                target,
            )
        run("docker", "start", target, monitor)
        wait_for(lambda: fresh_after(epoch))
        for old, name in zip(before, (monitor, target)):
            stable(old, identity(inspect(name)))
        events["restored_utc"] = datetime.datetime.now(datetime.UTC).isoformat()
        events["observed_recovery_s"] = time.monotonic() - began

    if action == "clone-rollback":
        restore()
        return {"restored": True, "volume": volume["Name"], "events": events}
    if not all(i["State"]["Running"] for i in infos):
        raise ValueError("Clone must be running before audit or fault")
    wait_for(lambda: state() == "1")
    if action == "clone-audit":
        return {"up": 1, "volume": volume["Name"], "containers": before}
    observed = False
    try:
        events["fault_requested_utc"] = datetime.datetime.now(datetime.UTC).isoformat()
        if action == "clone-monitor-failure":
            run("docker", "stop", "--time", "10", monitor)
            observed = not inspect(monitor)["State"]["Running"]
        elif action == "clone-network-negative":
            run("docker", "network", "disconnect", network["Name"], target)
            wait_for(lambda: state() == "0")
            observed = True
        else:
            raise ValueError("Unknown clone action")
        events["fault_observed_utc"] = datetime.datetime.now(datetime.UTC).isoformat()
        time.sleep(seconds)
    finally:
        restore()
    if not observed:
        raise ValueError("Fault was not observed")
    return {
        "fault_observed": observed,
        "recovered_up": 1,
        "volume": volume["Name"],
        "duration_s": seconds,
        "containers_before": before,
        "events": events,
    }


def execute(action, service="node-exporter", seconds=10, approved=False):
    if action not in (
        "audit",
        "exporter-restart",
        "clone-audit",
        "clone-monitor-failure",
        "clone-network-negative",
        "clone-rollback",
    ):
        raise ValueError("Unknown recovery action")
    if action not in ("audit", "clone-audit") and not approved:
        raise ValueError("Mutating recovery procedure requires explicit --execute")
    started = datetime.datetime.now(datetime.UTC).isoformat()
    if action in ("audit", "clone-audit"):
        result = (
            exporter(action, service) if action == "audit" else clone(action, seconds)
        )
    else:
        with locked():
            result = (
                exporter(action, service)
                if action == "exporter-restart"
                else clone(action, seconds)
            )
    return {
        "action": action,
        "start_utc": started,
        "end_utc": datetime.datetime.now(datetime.UTC).isoformat(),
        "end_unix_seconds": time.time(),
        "result": result,
    }


if __name__ == "__main__":

    def interrupted(_signum, _frame):
        raise ValueError("Interrupted recovery; verify restoration")

    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action",
        choices=[
            "audit",
            "exporter-restart",
            "clone-audit",
            "clone-monitor-failure",
            "clone-network-negative",
            "clone-rollback",
        ],
    )
    parser.add_argument("--service", choices=list(EXPORTERS), default="node-exporter")
    parser.add_argument("--seconds", type=int, default=10)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    print(
        json.dumps(
            execute(args.action, args.service, args.seconds, args.execute), indent=2
        )
    )
