"""M1 transport for M2 ground-truth protocol v1. No database access."""
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from uuid import UUID, uuid4

SOURCE = Path("/srv/aiops/data/runs")
RUNTIME = Path("/run/aiops-m2-sync")
BATCH = RUNTIME / "batch"
METRICS = Path("/var/lib/node_exporter/textfile_collector")
WORKER = Path("/srv/aiops/m2/ground-truth/metrics/ground_truth.prom")
LOCK = RUNTIME / "send.lock"
SENDER_USER = "aiops-sync"
RUNUSER = "/usr/sbin/runuser"
CF6C = "88cf4ab0-130c-464b-80b0-e3dc54e69e1e"
MARKER = ".sync-state.json"
FILES = ("run.started.ndjson", "run.finished.ndjson", "config.json", "timeline.ndjson")
SSH = ("/usr/bin/ssh -F /dev/null -o BatchMode=yes -o IdentitiesOnly=yes "
       "-o StrictHostKeyChecking=yes -o UpdateHostKeys=no -o ConnectTimeout=10 "
       "-o UserKnownHostsFile=/etc/aiops-sync-known-hosts "
       "-o GlobalKnownHostsFile=/dev/null -i /var/lib/aiops-sync/.ssh/id_ed25519")
DIRECTORY = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY


def bounded_read(directory, name):
    fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("unsafe metadata")
        limit = 2 * 1024 * 1024
        data = f.read(limit + 1)
        if len(data) > limit:
            raise ValueError("oversized metadata")
        return data


def capture(directory, name, batch):
    if "run.finished.ndjson" not in os.listdir(directory):
        return
    data = {}
    for filename in FILES:
        try:
            data[filename] = bounded_read(directory, filename)
        except FileNotFoundError:
            if filename in FILES[:2]:
                raise
    start, end = (json.loads(data[f]) for f in FILES[:2])
    if start["run_id"] != name or end["run_id"] != name:
        raise ValueError("run ID mismatch")
    if not (end["status"] == "failed_or_interrupted" or
            (end["status"] == "completed" and end["exit_code"] == 0)):
        raise ValueError("invalid finish")
    for record in (start, end):
        digest = record.get("config_hash")
        if digest and digest != "unknown" and hashlib.sha256(data["config.json"]).hexdigest() != digest:
            raise ValueError("configuration mismatch")
    if name == CF6C or any(r.get("scenario") == "container_failure_validation"
                           or r.get("exclude_from_ml") or r.get("profile") == "validation"
                           for r in (start, end)):
        batch = batch / ".audit"
    dest = batch / name
    dest.mkdir(parents=True)
    for filename, content in data.items():
        (dest / filename).write_bytes(content)


def snapshot(source, batch):
    with LOCK.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _snapshot(source, batch)


def _snapshot(source, batch):
    # Run as root to read protected producer metadata. Never follow source links.
    if batch.exists():
        shutil.rmtree(batch)
    batch.mkdir(mode=0o2750)
    root = os.open(source, DIRECTORY)
    try:
        for name in os.listdir(root):
            try:
                if str(UUID(name)) != name:
                    continue
            except ValueError:
                continue
            directory = os.open(name, DIRECTORY, dir_fd=root)
            try:
                capture(directory, name, batch)
            finally:
                os.close(directory)
    finally:
        os.close(root)
    # Only the dedicated group can read this copy. Original modes stay intact.
    for path in batch.rglob("*"):
        path.chmod(0o2750 if path.is_dir() else 0o640)
    batch.chmod(0o2750)


def transfer(source, ssh=None, sender_user=None):
    ssh = SSH if ssh is None else ssh
    marker = source.is_file()
    # rrsync owns the destination root. SSH supplies the connection timeout.
    cmd = ["/usr/bin/rsync", "-rt", "--delay-updates", "--timeout=30",
           "--ignore-times" if marker else "--ignore-existing",
           "--chmod=D750,F640", "-e", ssh,
           str(source) + ("" if marker else "/"), "aiops-ingest@10.10.1.1:./"]
    if sender_user is not False:
        cmd = [RUNUSER, "-u", SENDER_USER if sender_user is None else sender_user,
               "--"] + cmd
    for attempt in range(3):
        try:
            subprocess.run(cmd, check=True, timeout=55, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
            return
        except (OSError, subprocess.SubprocessError):
            if attempt == 2:
                raise RuntimeError("metadata transport failed") from None
            time.sleep(2 ** attempt)


def utc():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def sync(batch, send=transfer):
    with LOCK.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _sync(batch, send)


def send_batch(source=SOURCE, batch=BATCH):
    with LOCK.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _snapshot(source, batch)
        _sync(batch, transfer)


def _sync(batch, send):
    count = sum(1 for p in batch.iterdir() if p.name != ".audit" and p.is_dir())
    state = dict(version=1, sync_id=str(uuid4()), started_at=utc(), completed_at=None,
                 run_directory_count=count, state="syncing")
    with tempfile.TemporaryDirectory(dir=batch.parent) as tmp:
        os.chmod(tmp, 0o2750)
        path = Path(tmp) / MARKER
        path.write_text(json.dumps(state) + "\n")
        path.chmod(0o640)
        send(path)
        send(batch)
        state.update(state="complete", completed_at=utc())
        path.write_text(json.dumps(state) + "\n")
        path.chmod(0o640)
        send(path)


def _push(batch):
    sync(batch)


def publish(target, data):
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
        f.write(data)
        os.fchmod(f.fileno(), 0o644)
    os.replace(f.name, target)


def relay(source, target):
    # M2 writes privately as rssp. Only numeric ground-truth gauges are public.
    directory = os.open(source.parent, DIRECTORY)
    try:
        data = bounded_read(directory, source.name)
    finally:
        os.close(directory)
    lines = data.splitlines()
    if not lines or not all(re.fullmatch(
            rb"aiops_ground_truth_[a-z_]+ [0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", line)
            for line in lines):
        raise ValueError("unexpected metric")
    publish(target, data)


if __name__ == "__main__":
    if sys.argv[1:] == ["snapshot"]:
        snapshot(SOURCE, BATCH)
    elif sys.argv[1:] == ["relay"]:
        relay(WORKER, METRICS / WORKER.name)
    elif sys.argv[1:] == ["push"]:
        ok = 0
        try:
            _push(BATCH)
            ok = 1
        finally:
            publish(METRICS / "aiops_sync.prom",
                    (f"aiops_metadata_sync_success {ok}\n"
                     f"aiops_metadata_sync_last_attempt_seconds {int(time.time())}\n").encode())
    elif sys.argv[1:] == ["send"]:
        ok = 0
        try:
            send_batch()
            ok = 1
        finally:
            publish(METRICS / "aiops_sync.prom",
                    (f"aiops_metadata_sync_success {ok}\n"
                     f"aiops_metadata_sync_last_attempt_seconds {int(time.time())}\n").encode())
    else:
        raise SystemExit("expected snapshot, push, send or relay")
