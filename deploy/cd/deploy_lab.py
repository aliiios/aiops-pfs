"""Operator-invoked node2 release transaction. Never builds or deletes volumes."""

import argparse
import fcntl
import hashlib
import json
import math
import os
import re
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.request import urlopen

from release import require, unique_keys, validate

STATE = Path("/var/lib/aiops-lab-release")
BASE = Path("/srv/aiops/project/infra/compose.s3.yml")
LOCK = Path("/run/lock/aiops-lab-scenario.lock")
APP = "aiops-s3-lab-api-1"
DEGRADATION_ENV = "AIOPS_ALLOW_DEGRADATION"


def degradation(descriptor):
    enabled = descriptor.get("allow_degradation", False)
    require(type(enabled) is bool, "Explicit boolean degradation intent required")
    fingerprint = descriptor.get("degradation_control_sha256")
    require(
        (
            enabled
            and isinstance(fingerprint, str)
            and re.fullmatch(r"[0-9a-f]{64}", fingerprint)
        )
        or (not enabled and fingerprint is None),
        "Reviewed degradation control fingerprint required only for opt-in",
    )
    return enabled, fingerprint


def idle_gate(value):
    require(
        isinstance(value, dict)
        and value.get("enabled") is True
        and value.get("active") is False
        and "state" in value
        and value["state"] is None,
        "Opt-in control must be enabled and idle without retained gate state",
    )


def read(path):
    return json.loads(path.read_text(), object_pairs_hook=unique_keys)


def sync_directory(path):
    directory = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def atomic(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
        json.dump(value, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
        tmp = Path(f.name)
    tmp.replace(path)
    sync_directory(path.parent)


def commit_state(path, value):
    if value is None:
        path.unlink(missing_ok=True)
        sync_directory(path.parent)
        require(not path.exists(), "Deployment state removal not confirmed")
    else:
        atomic(path, value)
        require(read(path) == value, "Deployment state commit not confirmed")


def stop_producer(backend):
    if not backend.traffic_stopped():
        backend.traffic(False)
    require(backend.traffic_stopped(), "Traffic producer stop not confirmed")


def command(*args, timeout=90):
    # Never echo daemon output: it can include private registry/auth details.
    result = subprocess.run(
        args, capture_output=True, text=True, timeout=timeout, check=False
    )
    require(result.returncode == 0, "Controlled deployment command failed")
    return result.stdout.strip()


class Docker:
    def compose(self, *args):
        return command(
            "docker",
            "compose",
            "-p",
            "aiops-s3",
            "-f",
            str(BASE),
            "-f",
            str(STATE / "active.json"),
            *args,
        )

    def preflight(self):
        require(socket.gethostname().split(".")[0] == "node2", "node2 only")
        command("mountpoint", "-q", "/srv/aiops")
        guard = Path("/var/lib/aiops-container-failure/pending.json")
        require(
            not guard.exists() and not guard.is_symlink(), "Pending scenario recovery"
        )
        names = command("docker", "ps", "--format", "{{.Names}}").splitlines()
        require(
            not any(
                n.startswith("aiops-k6-") and n != "aiops-k6-continuous" for n in names
            ),
            "Conflicting experiment traffic",
        )
        model = json.loads(
            command(
                "docker",
                "compose",
                "-p",
                "aiops-s3",
                "-f",
                str(BASE),
                "config",
                "--format",
                "json",
            )
        )
        require(set(model["services"]) == {"lab-api"}, "Unexpected Compose services")
        app = model["services"]["lab-api"]
        require(
            not app.get("privileged") and app.get("network_mode") != "host",
            "Unexpected application isolation",
        )
        require(
            float(app["cpus"]) == 1 and int(app["mem_limit"]) == 268435456,
            "Unexpected resource limits",
        )
        require(
            [
                (p.get("host_ip"), str(p["published"]), p["target"], p["protocol"])
                for p in app["ports"]
            ]
            == [("10.10.1.3", "8081", 8080, "tcp")],
            "Unexpected published ports",
        )
        planned = []
        for mount in app.get("volumes", []):
            source = mount.get("source")
            require(source and mount["type"] in ("bind", "volume"), "Unsupported mount")
            if mount["type"] == "volume":
                source = model["volumes"][source]["name"]
            planned.append(
                [
                    mount["type"],
                    source,
                    mount["target"],
                    not mount.get("read_only", False),
                ]
            )
        pending = STATE / "pending.json"
        mounts = (
            read(pending)["before"]["mounts"]
            if pending.exists()
            else self.snapshot()["mounts"]
        )
        require(sorted(planned) == mounts, "Compose mount drift")

    def snapshot(self):
        info = json.loads(command("docker", "inspect", APP))[0]
        labels = info["Config"].get("Labels", {})
        require(
            labels.get("com.docker.compose.project") == "aiops-s3"
            and labels.get("com.docker.compose.service") == "lab-api",
            "Unexpected container ownership",
        )
        values = [
            item.split("=", 1)[1]
            for item in info["Config"].get("Env", [])
            if item.startswith(DEGRADATION_ENV + "=")
        ]
        require(values in ([], ["0"], ["1"]), "Ambiguous degradation environment")
        result = {
            "image": info["Image"],
            "running": info["State"]["Running"],
            "mounts": sorted(
                [
                    [m["Type"], m.get("Name") or m["Source"], m["Destination"], m["RW"]]
                    for m in info["Mounts"]
                ]
            ),
            "allow_degradation": values == ["1"],
        }
        if result["allow_degradation"]:
            require(
                info["Config"].get("User") in ("65534", "65534:65534"),
                "Opt-in application must run as UID65534",
            )
            # Read-only status only: deployment never arms/clears an experiment.
            idle_gate(
                json.loads(
                    command(
                        "docker",
                        "exec",
                        "--user",
                        "65534:65534",
                        APP,
                        "python",
                        "-IB",
                        "/app/fault.py",
                        "status",
                    )
                )
            )
            result["degradation_control_sha256"] = command(
                "docker",
                "exec",
                "--user",
                "65534:65534",
                APP,
                "python",
                "-IB",
                "-c",
                'import hashlib;print(hashlib.sha256(open("/app/fault.py","rb").read()).hexdigest())',
            )
            degradation(result)
        return result

    def image(self, descriptor, pull=False):
        enabled, fingerprint = degradation(descriptor)
        image = descriptor["image"]
        if descriptor.get("release"):
            validate(descriptor["release"])
            require(image == descriptor["release"]["image"], "Release/image mismatch")
            if pull:
                command("docker", "pull", "--platform", "linux/amd64", image)
        else:
            require(
                re.fullmatch(r"sha256:[0-9a-f]{64}", image), "Invalid bootstrap image"
            )
        info = json.loads(command("docker", "image", "inspect", image))[0]
        if descriptor.get("release"):
            require(image in info.get("RepoDigests", []), "Digest not present locally")
            require(
                info["Os"] == "linux" and info["Architecture"] == "amd64",
                "Wrong platform",
            )
            require(
                info["Config"]
                .get("Labels", {})
                .get("org.opencontainers.image.revision")
                == descriptor["release"]["commit"],
                "Revision mismatch",
            )
        if enabled:
            require(
                info["Config"].get("User") in ("65534", "65534:65534"),
                "Opt-in image must run as UID65534",
            )
            # No host mounts, sockets, service or gate mutation in this bounded
            # capability check. Verify the approved image before stopping traffic.
            script = (
                "import hashlib,importlib.util,json,os,signal;signal.alarm(10);"
                "assert os.geteuid()==65534;"
                "assert hashlib.sha256(open('/app/fault.py','rb').read()).hexdigest()=="
                + repr(fingerprint)
                + ";"
                "s=importlib.util.spec_from_file_location('reviewed_fault','/app/fault.py');"
                "m=importlib.util.module_from_spec(s);s.loader.exec_module(m);"
                "print(json.dumps(m.status()))"
            )
            idle_gate(
                json.loads(
                    command(
                        "docker",
                        "run",
                        "--rm",
                        "--pull=never",
                        "--network=none",
                        "--read-only",
                        "--cap-drop=ALL",
                        "--security-opt=no-new-privileges:true",
                        "--cpus=0.25",
                        "--memory=64m",
                        "--memory-swap=64m",
                        "--pids-limit=32",
                        "--user=65534:65534",
                        "--env",
                        DEGRADATION_ENV + "=1",
                        "--entrypoint=python",
                        image,
                        "-IB",
                        "-c",
                        script,
                    )
                )
            )
        return info["Id"]

    def activate(self, descriptor):
        enabled, _ = degradation(descriptor)
        atomic(
            STATE / "active.json",
            {
                "services": {
                    "lab-api": {
                        "image": descriptor["image"],
                        "environment": {DEGRADATION_ENV: "1" if enabled else "0"},
                    }
                }
            },
        )
        # Override only the image and explicit opt-in; retain all safety limits.
        self.compose("config", "--quiet")
        self.compose(
            "up",
            "-d",
            "--no-build",
            "--pull",
            "never",
            "--no-deps",
            "--force-recreate",
            "lab-api",
        )

    def traffic_status(self):
        fields = dict(
            line.split("=", 1)
            for line in command(
                "systemctl",
                "show",
                "aiops-traffic.service",
                "--property=Id,LoadState,ActiveState,SubState,MainPID,ControlGroup",
                timeout=10,
            ).splitlines()
        )
        require(
            fields.get("Id") == "aiops-traffic.service"
            and fields.get("LoadState") == "loaded"
            and fields.get("ActiveState") in ("active", "inactive", "failed"),
            "Traffic producer state uncertain",
        )
        return fields

    def traffic_active(self):
        return self.traffic_status()["ActiveState"] == "active"

    def traffic_stopped(self):
        fields = self.traffic_status()
        if not (
            fields["ActiveState"] in ("inactive", "failed")
            and fields.get("SubState") in ("dead", "failed")
            and fields.get("MainPID") == "0"
            and fields.get("ControlGroup") == ""
        ):
            return False
        # ExecStop tolerates Docker errors; independently verify no k6 container
        # survived it. Never stop an untracked/foreign container to make it pass.
        names = command("docker", "ps", "--format", "{{.Names}}").splitlines()
        return not any(name.startswith("aiops-k6-") for name in names)

    def traffic(self, active):
        command("systemctl", "start" if active else "stop", "aiops-traffic.service")

    def smoke(self):
        for _ in range(10):
            try:
                for path, expected in [
                    ("/health", "Healthy"),
                    ("/", "AIOps Lab Application"),
                    ("/metrics", "app_requests_total"),
                ]:
                    with urlopen("http://10.10.1.3:8081" + path, timeout=3) as response:
                        body = response.read(65536).decode()
                        require(response.status == 200, "Smoke response failed")
                        if path == "/metrics":
                            for name in ("app_requests_total", "app_errors_total"):
                                match = re.search(
                                    r"^" + name + r"\s+(\S+)\s*$", body, re.MULTILINE
                                )
                                require(
                                    match is not None, "Missing application counter"
                                )
                                value = float(match[1])
                                require(
                                    math.isfinite(value) and value >= 0,
                                    "Invalid counter",
                                )
                        else:
                            require(body.strip() == expected, "Smoke response failed")
                return
            except (OSError, ValueError):
                time.sleep(2)
        raise ValueError("Application smoke failed")


def verify(backend, descriptor):
    expected = backend.image(descriptor)
    current = backend.snapshot()
    require(current.get("running", True), "Application not running")
    require(current["image"] == expected, "Running image differs")
    require(current["mounts"] == descriptor["mounts"], "Volume/mount identity changed")
    require(
        degradation(current) == degradation(descriptor),
        "Degradation configuration differs",
    )
    backend.smoke()


def transact(
    backend,
    action,
    release=None,
    allow_degradation=False,
    degradation_control_sha256=None,
):
    """Called under the shared scenario lock; pending survives failed recovery."""
    backend.preflight()
    state_path, pending_path = STATE / "state.json", STATE / "pending.json"
    state = read(state_path) if state_path.exists() else None
    pending = read(pending_path) if pending_path.exists() else None
    base_hash = hashlib.sha256(BASE.read_bytes()).hexdigest()
    if state:
        require(
            state["base_sha256"] == base_hash, "Compose drift requires separate review"
        )
    require(action in ("apply", "rollback"), "Invalid action")
    require(
        action == "apply"
        or (allow_degradation is False and degradation_control_sha256 is None),
        "Rollback restores recorded configuration; no new opt-in allowed",
    )
    require(
        not pending or action == "rollback",
        "Interrupted transaction: recover with rollback",
    )
    if pending:
        require(pending["base_sha256"] == base_hash, "Pending Compose drift")
        target, resume = pending["before"], pending["resume_traffic"]
        stop_producer(backend)
        backend.activate(target)
        verify(backend, target)
        commit_state(state_path, pending["state_before"])
        if resume:
            backend.traffic(True)
        pending_path.unlink()
        return "Recovered interrupted transaction"
    before = state["current"] if state else dict(backend.snapshot(), release=None)
    verify(backend, before)
    if action == "apply":
        validate(release)
        target = {
            "image": release["image"],
            "release": release,
            "mounts": before["mounts"],
            "allow_degradation": allow_degradation,
        }
        if degradation_control_sha256 is not None:
            target["degradation_control_sha256"] = degradation_control_sha256
    else:
        require(state and state.get("previous"), "No retained N-1")
        target = state["previous"]
    degradation(target)
    backend.image(target, pull=action == "apply")
    if before["image"] == target["image"] and degradation(before) == degradation(
        target
    ):
        return "Unchanged; smoke passed"
    resume = backend.traffic_active()
    atomic(
        pending_path,
        {
            "before": before,
            "target": target,
            "resume_traffic": resume,
            "base_sha256": base_hash,
            "state_before": state,
        },
    )
    try:
        stop_producer(backend)
        backend.activate(target)
        verify(backend, target)
        commit_state(
            state_path,
            {
                "current": target,
                "previous": before if action == "apply" else None,
                "base_sha256": base_hash,
            },
        )
        if resume:
            backend.traffic(True)
    except BaseException:
        # Do not clear pending or resume traffic if restore/smoke fails.
        stop_producer(backend)
        backend.activate(before)
        verify(backend, before)
        commit_state(state_path, state)
        if resume:
            backend.traffic(True)
        pending_path.unlink()
        raise
    pending_path.unlink()
    return "Release activated and smoke passed"


@contextmanager
def scenario_lock():
    fd = os.open(LOCK, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a") as lock:
        info = os.fstat(lock.fileno())
        require(
            info.st_uid == os.geteuid()
            and stat.S_ISREG(info.st_mode)
            and info.st_nlink == 1,
            "Unsafe scenario lock",
        )
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def main(args):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    apply = actions.add_parser("apply")
    apply.add_argument("manifest", type=Path)
    apply.add_argument("--allow-degradation", action="store_true")
    apply.add_argument("--degradation-control-sha256")
    actions.add_parser("rollback")
    parsed = parser.parse_args(args)
    action = parsed.action
    enabled = getattr(parsed, "allow_degradation", False)
    fingerprint = getattr(parsed, "degradation_control_sha256", None)
    degradation(
        {"allow_degradation": enabled, "degradation_control_sha256": fingerprint}
    )
    release = read(parsed.manifest) if action == "apply" else None
    if release is not None:
        validate(release)
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = STATE.lstat()
    require(
        os.geteuid() == 0
        and stat.S_ISDIR(info.st_mode)
        and info.st_uid == 0
        and info.st_mode & 0o077 == 0,
        "Private root-owned state required",
    )
    with scenario_lock():
        print(transact(Docker(), action, release, enabled, fingerprint))


if __name__ == "__main__":

    def interrupted(_signum, _frame):
        raise ValueError("Interrupted; recovery required")

    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    try:
        main(sys.argv[1:])
    except Exception:  # noqa: BLE001 -- CLI must not expose daemon/auth output.
        sys.exit(
            "Controlled release failed. Inspect private state and pending recovery; no secrets logged."
        )
