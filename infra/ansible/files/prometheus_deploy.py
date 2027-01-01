"""Apply an Ansible-staged S1 deployment. Local validation uses a disposable promtool container."""
import fcntl
import hashlib
import json
import math
import re
from datetime import datetime
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import urlopen

LIVE = Path("/srv/aiops/project")
BACKUPS = Path("/srv/aiops/backup/prometheus")
PROM = Path("monitoring/prometheus")
COMPOSE = Path("infra/compose.s1.yml")
BLACKBOX = Path("monitoring/blackbox/blackbox.yml")
CONFIG = Path("prometheus.yml")
INCIDENTS = Path("rules/incidents.yml")
HEALTH = Path("rules/health.yml")
HEALTH_RECORDINGS = {"target_expected", "target_health", "target_absent",
                     "etl_dependencies_healthy", "etl_lag_s", "etl_cursor_age_s", "etl_stale"}
ALERTS = {"AIOpsIncidentActive", "AIOpsIncidentSourceDown", "AIOpsApiDown"}
# These are the two supported S1 layouts. Review changes to targets or
# recording groups together with the deployment and recovery checks.
RECORDINGS = {
    "aiops-host": {"cpu_pct", "ram_pct", "disk_pct", "net_rx_Bps", "net_tx_Bps",
                   "net_err_ps", "uptime_s"},
    "aiops-lab": {"cpu_pct", "ram_pct", "availability", "latency_ms", "err_pct"},
}
API_TARGET = ("aiops-api", "aiops-api:8000")
ETL_TARGET = ("etl", "etl:9108")
ML_TARGET = ("ml-worker", "10.10.1.2:9108")
MAX_ETL_SCRAPE_AGE_S = 60  # Four intervals of the configured 15-second job.
BASE_TARGETS = {
    ("prometheus", "localhost:9090"),
    ("app", "10.10.1.3:8081"),
    ("blackbox", "http://prometheus:9090/-/ready"),
    ("blackbox", "http://10.10.1.3:8081/health"),
    *((job, f"10.10.1.{host}:{port}") for host in (1, 2, 3)
      for job, port in [("node", 9100), ("cadvisor", 8080)]),
}


def run(*args):
    try:
        return subprocess.check_output(args, text=True).strip()
    except subprocess.CalledProcessError as error:
        if "/bin/promtool" in args:
            print(error.output, file=sys.stderr)
        raise


def compose(root, *args):
    return run("docker", "compose", "-f", root / COMPOSE, *args)


def check_config_mount(directory, mounts):
    # A child mount can pin an old inode or hide the rules directory.
    root = Path("/etc/prometheus")
    relevant = [(Path(dst), kind, src, ro) for dst, kind, src, ro in mounts
                if Path(dst).is_relative_to(root)]
    if not directory.is_dir() or relevant != [(root, "bind", str(directory), True)]:
        raise RuntimeError("Expected a single read-only configuration directory bind mount")


def validate(root, integrated=True):
    service = json.loads(compose(root, "config", "--format", "json"))["services"]["prometheus"]
    directory = root / PROM
    check_config_mount(directory, (
        (m["target"], m["type"], m.get("source"), m.get("read_only", False))
        for m in service["volumes"]
    ))
    output = run("docker", "run", "--rm", "--pull=never", "--network=none",
                 "--mount", f"type=bind,src={directory},dst=/etc/prometheus,readonly",
                 "--entrypoint", "/bin/promtool", service["image"],
                 "check", "config", "/etc/prometheus/prometheus.yml")
    print(output)
    expected = {"host.yml", "lab.yml"}
    if (directory / HEALTH).exists():
        expected.add(HEALTH.name)
    if integrated:
        expected.add(INCIDENTS.name)
    found = {p.name for p in (directory / "rules").glob("*.yml")}
    if found != expected or any(f"Checking /etc/prometheus/rules/{p}" not in output.splitlines()
                                for p in expected):
        raise RuntimeError("Missing or undiscovered rule file")
    return service["image"]


def api(path):
    with urlopen("http://127.0.0.1:9090/api/v1/" + path, timeout=3) as response:
        return json.load(response)["data"]


def wait_for(check):
    for _ in range(30):
        try:
            if check():
                return
        except (URLError, TimeoutError):
            pass
        time.sleep(2)
    raise RuntimeError("Prometheus verification timed out")


def ready():
    with urlopen("http://127.0.0.1:9090/-/ready", timeout=3) as response:
        return response.status == 200


def targets():
    return api("targets?state=active")["activeTargets"]


def healthy_scrapes():
    return {(t["labels"]["job"], t["labels"]["instance"]): t["lastScrape"]
            for t in targets() if t["health"] == "up" and not t.get("lastError")}


def etl_configured():
    """PR #82 owns scrape configuration; support its activation and rollback."""
    path = LIVE / PROM / CONFIG
    return path.is_file() and bool(re.search(
        r'''^\s*-\s*job_name:\s*['"]?etl['"]?\s*$''', path.read_text(), re.MULTILINE))


def ml_configured():
    path = LIVE / PROM / CONFIG
    return path.is_file() and bool(re.search(
        r"^\s*-\s*job_name:\s*['\"]?ml-worker['\"]?\s*$", path.read_text(), re.MULTILINE))


def layout_ok(expect_m4):
    """Verify the known S1 baseline, plus M4 only for integrated snapshots."""
    groups = api("rules")["groups"]
    expected = {group: ("recording", {"aiops:" + name for name in names})
                for group, names in RECORDINGS.items()}
    # The on-disk snapshot determines the layout, including legacy rollback.
    if (LIVE / PROM / HEALTH).exists():
        expected["aiops-health"] = ("recording", {"aiops:" + name for name in HEALTH_RECORDINGS})
    if expect_m4:
        expected["aiops-incidents"] = ("alerting", ALERTS)
    if len(groups) != len(expected) or {g["name"] for g in groups} != set(expected):
        return False
    for group in groups:
        kind, names = expected[group["name"]]
        rules = group["rules"]
        if (len(rules) != len(names) or {r["name"] for r in rules} != names
                or any(r.get("type") != kind or r.get("health") != "ok" or r.get("lastError")
                       for r in rules)):
            return False
    active = targets()
    keys = {(t["labels"]["job"], t["labels"]["instance"]) for t in active}
    wanted = BASE_TARGETS | ({API_TARGET} if expect_m4 else set())
    if etl_configured():
        wanted.add(ETL_TARGET)
    if ml_configured():
        wanted.add(ML_TARGET)
    if len(active) != len(wanted) or keys != wanted:
        return False
    managers = api("alertmanagers")["activeAlertmanagers"]
    if not expect_m4:
        return not managers
    return len(managers) == 1 and managers[0]["url"].startswith("http://alertmanager:9093/")


def scrapes_ok(previous, expect_m4=True):
    current = healthy_scrapes()
    if etl_configured() and not current.get(ETL_TARGET):
        return False
    if ml_configured() and not current.get(ML_TARGET):
        return False
    # Explicit removal of M4 also retires the API scrape.
    if any(key not in current or current[key] == stamp for key, stamp in previous.items()
           if (expect_m4 or key != API_TARGET) and (key != ETL_TARGET or etl_configured())
           and (key != ML_TARGET or ml_configured())):
        return False
    if not expect_m4:
        return True
    if API_TARGET not in current:
        return False
    # A zero is a valid outage signal. Keep the alert that reports it active.
    samples = api("query?query=aiops_source_up%7Bjob%3D%22aiops-api%22%7D")["result"]
    if len(samples) != 1 or samples[0]["metric"].get("target_id") != "s1.aiops-api":
        return False
    if samples[0]["value"][1] != "1":
        print("WARNING: M4 reports an unhealthy incident source")
    return True


def etl_scrape_fresh(after):
    """A configured ETL needs a real successful scrape beyond the phase boundary."""
    if not etl_configured():
        return True
    return scrape_fresh(ETL_TARGET, after)


def ml_scrape_fresh(after):
    return not ml_configured() or scrape_fresh(ML_TARGET, after)


def scrape_fresh(target, after):
    stamp = healthy_scrapes().get(target)
    if not stamp or after is None:
        return False
    try:
        parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return False
        sampled_at = parsed.timestamp()
    except (ValueError, TypeError, OverflowError):
        return False
    now = time.time()
    return after < sampled_at <= now and now - sampled_at <= MAX_ETL_SCRAPE_AGE_S


def reload_metrics():
    # Read both gauges directly. A PromQL query can return a stale self-scrape.
    success = "prometheus_config_last_reload_successful"
    timestamp = "prometheus_config_last_reload_success_timestamp_seconds"
    values = {}
    with urlopen("http://127.0.0.1:9090/metrics", timeout=3) as response:
        for line in response:
            fields = line.decode().split()
            if fields and fields[0] in (success, timestamp):
                if fields[0] in values or len(fields) < 2:
                    raise RuntimeError("Ambiguous reload metric")
                values[fields[0]] = float(fields[1])
    if (values.get(success) not in (0, 1)
            or not math.isfinite(values.get(timestamp, math.nan)) or values[timestamp] <= 0):
        raise RuntimeError("Missing or invalid Prometheus reload metrics")
    return values[success], values[timestamp]


def reload_config(container, expect_m4):
    # Avoid same-second timestamps on closely spaced reloads, including rollback.
    time.sleep(1)
    _, previous = reload_metrics()
    run("docker", "kill", "--signal=SIGHUP", container)
    loaded_at = None

    def loaded():
        nonlocal loaded_at
        success, timestamp = reload_metrics()
        if success == 1 and timestamp > previous and ready() and layout_ok(expect_m4):
            loaded_at = timestamp
            return True
        return False

    wait_for(loaded)
    return loaded_at


def install(source, dest):
    # A directory bind mount sees atomic file replacements, not a swapped directory.
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as tmp:
        path = Path(tmp.name)
    try:
        shutil.copy2(source, path)
        path.replace(dest)
    finally:
        path.unlink(missing_ok=True)


def files(directory):
    return [CONFIG, *(p.relative_to(directory) for p in sorted((directory / "rules").glob("*.yml")))]


def sync(source, dest):
    for name in files(source):
        if not (dest / name).exists() or (source / name).read_bytes() != (dest / name).read_bytes():
            install(source / name, dest / name)
    for optional in (INCIDENTS, HEALTH):
        if not (source / optional).exists():
            (dest / optional).unlink(missing_ok=True)


def manifest(root):
    paths = [COMPOSE, BLACKBOX, *(PROM / name for name in files(root / PROM))]
    return {str(p): hashlib.sha256((root / p).read_bytes()).hexdigest() for p in paths}


def activate(root, container, expect_m4, previous):
    """Use the same validation and evidence gates for apply and every restore."""
    sync(root / PROM, LIVE / PROM)
    if manifest(LIVE) != manifest(root):
        raise RuntimeError("Installed configuration differs from candidate")
    validate(LIVE, expect_m4)
    loaded_at = reload_config(container, expect_m4)
    # Require new samples after the reload, including newly discovered targets.
    before = {**previous, **healthy_scrapes()}
    wait_for(lambda: scrapes_ok(before, expect_m4) and etl_scrape_fresh(loaded_at) and ml_scrape_fresh(loaded_at))


def verify_snapshot(root):
    if manifest(root) != json.loads((root / "manifest.json").read_text()):
        raise RuntimeError("Snapshot contents changed")


def update(root, container, expect_m4, restoring=False):
    candidate = root / PROM
    current = LIVE / PROM
    pending = BACKUPS / "pending"
    previous = healthy_scrapes()
    if pending.exists():
        # Interrupted writes are not a valid new baseline, even if promtool passes.
        activate(root, container, expect_m4, previous)
        pending.unlink()
        print("CHANGED: recovered interrupted deployment")
        return
    if set(files(current)) - {INCIDENTS, HEALTH} != set(files(candidate)) - {INCIDENTS, HEALTH}:
        raise RuntimeError("Unexpected rule set drift; reconcile before deployment")
    unchanged = files(current) == files(candidate) and all(
        (current / p).read_bytes() == (candidate / p).read_bytes() for p in files(current)
    )
    if unchanged and not restoring:
        if (not layout_ok(True) or not scrapes_ok({})
                or not etl_scrape_fresh(time.time() - MAX_ETL_SCRAPE_AGE_S)
                or not ml_scrape_fresh(time.time() - MAX_ETL_SCRAPE_AGE_S)):
            raise RuntimeError("Disk unchanged but runtime unhealthy or incomplete")
        print("Configuration unchanged")
        return

    backup = Path(tempfile.mkdtemp(dir=BACKUPS, prefix="snapshot-"))
    shutil.copytree(current, backup / PROM)
    for name in [COMPOSE, BLACKBOX]:
        install(LIVE / name, backup / name)
    validate(backup, (current / INCIDENTS).exists())
    (backup / "manifest.json").write_text(json.dumps(manifest(backup)))
    print("Backup:", backup, flush=True)
    # Publish only a complete, validated snapshot before touching the live files.
    marker = backup / "marker"
    marker.write_text(backup.name)
    marker.replace(pending)
    try:
        activate(root, container, expect_m4, previous)
    except Exception:
        print("Activation failed, restoring", backup, file=sys.stderr)
        verify_snapshot(backup)
        baseline_m4 = (backup / PROM / INCIDENTS).exists()
        validate(backup, baseline_m4)
        activate(backup, container, baseline_m4, previous)
        pending.unlink()
        raise
    pending.unlink()
    print("CHANGED: configuration reloaded")


def deploy(stage, restore):
    pending = BACKUPS / "pending"
    if pending.exists() and (not restore or restore != pending.read_text()):
        raise RuntimeError(f"Interrupted transaction. Recover with prometheus_restore={pending.read_text()}")
    root = stage
    if restore:
        root = (BACKUPS / restore).resolve()
        if root.parent != BACKUPS or root.name != restore or not restore.startswith("snapshot-"):
            raise ValueError("Expected a snapshot directory under the backup root")
        verify_snapshot(root)
    expect_m4 = not restore or (root / PROM / INCIDENTS).exists()
    image = validate(root, expect_m4)
    container = compose(stage, "ps", "--all", "--quiet", "prometheus")
    if not container:
        if restore:
            raise RuntimeError("Restore requires a running deployment")
        for name in [COMPOSE, BLACKBOX, PROM / CONFIG]:
            if (LIVE / name).exists() and (LIVE / name).read_bytes() != (root / name).read_bytes():
                raise RuntimeError("Existing deployment files without a container; inspect first")
        if any(not (root / PROM / "rules" / p.name).is_file() or
               (root / PROM / "rules" / p.name).read_bytes() != p.read_bytes()
               for p in (LIVE / PROM / "rules").glob("*.yml")):
            raise RuntimeError("Existing rules without a container; inspect first")
        for name in [COMPOSE, BLACKBOX]:
            install(root / name, LIVE / name)
        sync(root / PROM, LIVE / PROM)
        started_after = time.time()
        compose(LIVE, "up", "-d", "--no-recreate", "--pull", "never")
        wait_for(ready)
        wait_for(lambda: layout_ok(True))
        if etl_configured() or ml_configured():
            # No previous snapshot exists on first startup: fail rather than warn.
            wait_for(lambda: etl_scrape_fresh(started_after) and ml_scrape_fresh(started_after))
        if not scrapes_ok({}):
            print("WARNING: S1 started, verify M4 scrapes once its services are available")
        print("CHANGED: started S1 services")
        return

    for name in [COMPOSE, BLACKBOX]:
        if (LIVE / name).read_bytes() != (root / name).read_bytes():
            raise RuntimeError(f"Separate infrastructure change required for {name}")
    check_container(container, image)
    flags = api("status/flags")
    if (flags.get("config.auto-reload") != "false"
            or flags.get("config.file") != "/etc/prometheus/prometheus.yml"):
        raise RuntimeError("Expected manual reload of /etc/prometheus/prometheus.yml")
    # Require readable gauges before touching files. Restore must remain
    # possible after a failed reload (success=0, previous timestamp retained).
    success, _ = reload_metrics()
    if not ready() or (not restore and success != 1):
        raise RuntimeError("Inspect unhealthy Prometheus before updating")
    update(root, container, expect_m4, restoring=bool(restore))


def check_container(container, image):
    info = json.loads(run("docker", "inspect", "--format",
                          '{"running":{{json .State.Running}},"image":{{json .Config.Image}},'
                          '"mounts":{{json .Mounts}}}', container))
    if not any(m["Destination"] == "/prometheus" and m.get("Name") == "aiops-s1_prometheus_data"
               and m["RW"] for m in info["mounts"]):
        raise RuntimeError("Unexpected Prometheus data volume")
    if not info["running"] or info["image"] != image:
        raise RuntimeError("Unexpected container state or image")
    check_config_mount(LIVE / PROM, (
        (m["Destination"], m["Type"], m.get("Source"), not m["RW"])
        for m in info["mounts"]
    ))


def main(action, directory, snapshot):
    if action not in ("apply", "restore") or bool(snapshot) != (action == "restore"):
        raise ValueError("Specify apply or restore with a snapshot")
    BACKUPS.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (BACKUPS / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        deploy(Path(directory), snapshot)


if __name__ == "__main__":
    main(*sys.argv[1:])
