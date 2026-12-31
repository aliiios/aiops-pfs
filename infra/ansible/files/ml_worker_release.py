"""Operator-approved S2 release preparation/transaction; no SQL or model training."""

import argparse
import csv
import fcntl
import hashlib
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path
from uuid import uuid4

ROOT = Path("/srv/aiops/ml/releases")
STATE = Path("/var/lib/aiops-ml-deployment")
CONFIG = Path("/etc/aiops-ml")
CREDS = Path("/srv/aiops/ml/credentials")
UNIT = "aiops-ml-worker.service"
SCENARIO = Path("/run/lock/aiops-lab-scenario.lock")
SHA = r"[a-f0-9]{64}"


def require(value, message):
    if not value:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic(path, value):
    data = value if isinstance(value, str) else json.dumps(value, sort_keys=True) + "\n"
    fd, name = tempfile.mkstemp(prefix="." + path.name, dir=path.parent)
    try:
        with os.fdopen(fd, "w") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, path)
        sync(path.parent)
    finally:
        Path(name).unlink(missing_ok=True)


def read(path):
    def pairs(items):
        value = {}
        for key, item in items:
            require(key not in value, "Duplicate manifest key")
            value[key] = item
        return value

    return json.loads(path.read_text(), object_pairs_hook=pairs)


def command(*args, timeout=90):
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    require(
        result.returncode == 0,
        "Controlled ML command failed; inspect private operator diagnostics",
    )
    return result.stdout.strip()


def approved(manifest):
    require(
        manifest.get("schema_version") == 1
        and manifest.get("status") == "approved_for_deployment",
        "Explicit deployment approval required",
    )
    require(
        all(
            isinstance(manifest.get(k), str) and manifest[k].strip()
            for k in ("approved_by", "evidence_ref")
        ),
        "Approval provenance required",
    )
    require(
        re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", manifest["release_id"])
        is not None,
        "Unsafe release ID",
    )
    require(
        re.fullmatch(r"ghcr[.]io/aliiios/[a-z0-9._-]+@sha256:" + SHA, manifest["image"])
        is not None,
        "Trusted GHCR digest required",
    )
    require(
        re.fullmatch(r"[a-f0-9]{40}", manifest["source_commit"]) is not None,
        "Image source commit required",
    )
    require(
        re.fullmatch(SHA, manifest["registry_sha256"]) is not None,
        "Pinned registry required",
    )
    require(
        re.fullmatch(SHA, manifest["ca_sha256"]) is not None, "Pinned M2 CA required"
    )
    files = manifest["files_sha256"]
    require(
        isinstance(files, dict) and {"registry.json", "approval.json"} <= set(files),
        "Complete M3 promoted release required",
    )
    require(
        files["registry.json"] == manifest["registry_sha256"],
        "Registry approval mismatch",
    )
    for name, sha in files.items():
        require(
            Path(name).name == name
            and not name.startswith(".")
            and re.fullmatch(SHA, sha),
            "Unsafe model inventory",
        )
    return manifest


PROFILES = ("host", "lab_api")
PROFILE_EVIDENCE = {
    "candidate-registry.json": "candidate_registry_sha256",
    "selection.json": "selection_sha256",
    "validation.json": "validation_report_sha256",
    "authorization.json": "authorization_sha256",
    "test.json": "test_report_sha256",
}
RELEASE_FIELDS = {
    "release_approval_sha256",
    "release_approved_by",
    "release_evidence_ref",
    "independent_evaluation",
    "selected_method",
    "selected_forecast_method",
}


def dual_profile_evidence(folder, registry, approval):
    """Check #125's composed evidence without re-evaluating scientific results."""
    require(
        registry.get("schema_version") == 1 and approval.get("schema_version") == 1,
        "Supported combined release schema required",
    )
    provenance = registry["provenance"]
    profiles = provenance.get("profiles")
    approval_sha = digest(folder / "approval.json")
    require(
        isinstance(profiles, dict)
        and set(profiles) == set(PROFILES)
        and set(approval.get("profiles", {})) == set(PROFILES),
        "Both independently approved profiles required",
    )
    require(
        provenance.get("approved_by") == approval["approved_by"]
        and provenance.get("approval_evidence_ref") == approval["evidence_ref"],
        "Combined release approval identity mismatch",
    )
    require(
        provenance.get("selected_methods")
        == {
            "host": "isolation_forest",
            "lab_api": "isolation_forest",
            "forecast": "linear",
        },
        "Runtime method policy mismatch",
    )
    expected = {"registry.json", "approval.json"}
    seen_runs = set()
    for profile in PROFILES:
        p = profiles[profile]
        pins = approval["profiles"][profile]
        require(
            p.get("profile") == profile and p.get("independent_evaluation") == pins,
            "Independent profile approval mismatch",
        )
        require(
            p.get("release_approval_sha256") == approval_sha
            and p.get("release_approved_by") == approval["approved_by"]
            and p.get("release_evidence_ref") == approval["evidence_ref"],
            "Profile release approval mismatch",
        )
        require(
            re.fullmatch(r"[a-f0-9]{40}", p.get("source_commit", ""))
            and isinstance(p.get("dataset_version"), str)
            and p["dataset_version"].strip(),
            "Profile training provenance required",
        )
        for key in (
            "baseline_config_sha256",
            "forecast_config_sha256",
            "dataset_manifest_sha256",
        ):
            require(
                re.fullmatch(SHA, p.get(key, "")), "Pinned profile provenance required"
            )
        require(
            p["dataset_manifest_sha256"] == pins["development_manifest_sha256"],
            "Profile dataset provenance mismatch",
        )
        base = {k: v for k, v in p.items() if k not in RELEASE_FIELDS}
        evidence = {}
        for suffix, key in PROFILE_EVIDENCE.items():
            filename = profile + "-" + suffix
            expected.add(filename)
            require(
                re.fullmatch(SHA, pins.get(key, ""))
                and pins[key] == digest(folder / filename),
                "Profile evidence hash mismatch",
            )
            evidence[suffix] = read(folder / filename)
        require(
            evidence["candidate-registry.json"]["provenance"] == base
            and evidence["validation.json"]["provenance"] == base
            and evidence["test.json"]["provenance"] == base,
            "Profile evidence provenance mismatch",
        )
        for suffix in ("selection.json", "authorization.json", "test.json"):
            require(
                evidence[suffix].get("profile") == profile,
                "Cross-profile evidence identity mismatch",
            )
        selection = evidence["selection.json"]
        require(
            selection.get("status") == "frozen_development_selection"
            and selection.get("production_approved") is False
            and selection.get("selected_method")
            == provenance["selected_methods"][profile]
            and p.get("selected_method") == selection["selected_method"]
            and evidence["test.json"].get("selected_method")
            == selection["selected_method"],
            "Profile selected method mismatch",
        )
        forecast = "linear" if profile == "host" else None
        require(
            selection.get("selected_forecast_method") == forecast
            and p.get("selected_forecast_method") == forecast
            and evidence["test.json"].get("selected_forecast_method") == forecast,
            "Profile forecast selection mismatch",
        )
        authorization = evidence["authorization.json"]
        require(
            authorization.get("status") == "approved_for_independent_evaluation"
            and authorization.get("test_run_ids") == pins["test_run_ids"],
            "Independent evaluation authorization mismatch",
        )
        for key in (
            "candidate_registry_sha256",
            "development_manifest_sha256",
            "evaluation_manifest_sha256",
            "selection_sha256",
            "validation_report_sha256",
        ):
            require(
                re.fullmatch(SHA, pins.get(key, ""))
                and authorization.get(key) == pins[key],
                "Authorized profile identity mismatch",
            )
        require(
            evidence["test.json"].get("status") == "independent_test_evaluated"
            and evidence["test.json"].get("partition") == "test"
            and evidence["test.json"].get("production_approved") is False
            and evidence["test.json"].get("authorization_sha256")
            == pins["authorization_sha256"]
            and evidence["test.json"].get("runs") == sorted(pins["test_run_ids"]),
            "Independent test identity mismatch",
        )
        runs = set()
        for values in (p["training_runs"], p["validation_runs"], pins["test_run_ids"]):
            require(
                isinstance(values, list)
                and values
                and all(isinstance(v, str) and v for v in values)
                and len(set(values)) == len(values)
                and not runs.intersection(values),
                "Overlapping or invalid profile run inventory",
            )
            runs.update(values)
        require(not seen_runs.intersection(runs), "Cross-profile run inventory overlap")
        seen_runs.update(runs)
        expected.update((profile + ".json", profile + ".joblib"))
    require(
        {p.name for p in folder.iterdir()} == expected,
        "Combined profile inventory mismatch",
    )
    entries = registry["isolation_forest_models"]
    require(
        len(entries) == 2 and {e["profile"] for e in entries} == set(PROFILES),
        "Both production model profiles required",
    )
    for entry in entries:
        profile = entry["profile"]
        require(
            entry["manifest"] == profile + ".json"
            and entry["artifact"] == profile + ".joblib",
            "Unexpected combined artifact layout",
        )
        model = read(folder / entry["manifest"])
        require(
            entry["manifest_sha256"] == digest(folder / entry["manifest"])
            and model["sha256"] == digest(folder / entry["artifact"])
            and model["provenance"] == profiles[profile]
            and model["status"] == "cloudlab_validated",
            "Combined model provenance mismatch",
        )
    for entry in registry["mad_models"]:
        profile = "lab_api" if entry["target_id"] == "s3.lab-api" else "host"
        require(
            entry["provenance"] == profiles[profile], "Combined MAD provenance mismatch"
        )


def bundle(folder, manifest):
    approved(manifest)
    require(
        not folder.is_symlink() and folder.is_dir(), "Unsafe model release directory"
    )
    require(
        {p.name for p in folder.iterdir()} == set(manifest["files_sha256"]),
        "Release inventory mismatch",
    )
    for name, sha in manifest["files_sha256"].items():
        p = folder / name
        require(
            p.is_file()
            and not p.is_symlink()
            and p.stat().st_nlink == 1
            and digest(p) == sha,
            "Untrusted model bytes",
        )
    registry = read(folder / "registry.json")
    require(
        registry.get("status") == "cloudlab_validated",
        "Promoted CloudLab registry required",
    )
    approval = read(folder / "approval.json")
    require(
        approval.get("status") == "approved_for_release"
        and approval.get("approved_by")
        and approval.get("evidence_ref"),
        "M3 scientific release approval required",
    )
    provenance = registry["provenance"]
    require(
        provenance["approval_sha256"] == digest(folder / "approval.json"),
        "Registry approval hash mismatch",
    )
    if "profiles" in provenance or "profiles" in approval:
        dual_profile_evidence(folder, registry, approval)
    else:
        # Retain legacy releases for cached N-1 rollback; never fall back from
        # an invalid combined release to the legacy shared-evidence contract.
        provenance = registry["provenance"]
        require(
            provenance.get("source_commit") == manifest["source_commit"],
            "Model/image source commit mismatch",
        )
        require(
            all(
                re.fullmatch(SHA, provenance.get(k, ""))
                for k in ("baseline_config_sha256", "forecast_config_sha256")
            ),
            "Pinned inference configuration required",
        )
        for filename, key in [
            ("selection.json", "selection_sha256"),
            ("validation.json", "validation_report_sha256"),
            ("test.json", "test_report_sha256"),
        ]:
            require(
                provenance[key] == digest(folder / filename),
                "M3 evidence hash mismatch",
            )
    return folder


def credentials(manifest):
    ca, pgpass = CREDS / "ca.crt", CREDS / "pgpass"
    require(
        not ca.is_symlink() and ca.is_file() and digest(ca) == manifest["ca_sha256"],
        "CA fingerprint mismatch",
    )
    require(
        ca.stat().st_uid == 0 and not ca.stat().st_mode & 0o022,
        "CA must be root-owned and protected",
    )
    require(not pgpass.is_symlink() and pgpass.is_file(), "Private pgpass required")
    s = pgpass.stat()
    require(
        s.st_uid == 10001 and stat.S_IMODE(s.st_mode) == 0o400,
        "pgpass requires UID10001 mode0400",
    )
    rows = [
        row
        for row in csv.reader(
            pgpass.read_text().splitlines(), delimiter=":", escapechar="\\"
        )
        if row and not row[0].startswith("#")
    ]
    require(
        len(rows) == 1
        and len(rows[0]) == 5
        and rows[0][:4] == ["10.10.1.1", "5432", "aiops", "aiops_ml_svc"]
        and rows[0][4],
        "Restricted M2 passfile required; wildcards forbidden",
    )


def record_approval(manifest):
    folder = STATE / "approvals"
    require(not folder.is_symlink(), "Unsafe approval directory")
    folder.mkdir(mode=0o700, exist_ok=True)
    sync(STATE)
    path = folder / (manifest["release_id"] + ".json")
    if path.exists():
        require(
            not path.is_symlink() and read(path) == manifest,
            "Release approval is immutable",
        )
    else:
        atomic(path, manifest)
    return path


def publish(source, manifest):
    bundle(source, manifest)
    require(ROOT.is_dir() and not ROOT.is_symlink(), "Private release root required")
    destination = ROOT / manifest["release_id"]
    if destination.exists():
        bundle(destination, manifest)
        record_approval(manifest)
        return destination
    size = sum((source / name).stat().st_size for name in manifest["files_sha256"])
    space = os.statvfs(ROOT)
    require(
        space.f_bavail * space.f_frsize >= size + 1024**3,
        "Insufficient model storage reserve",
    )
    stage = Path(tempfile.mkdtemp(prefix=".stage-", dir=ROOT))
    os.chown(stage, 0, 10001)
    stage.chmod(0o750)
    for name in manifest["files_sha256"]:
        target = stage / name
        shutil.copyfile(source / name, target)
        os.chown(target, 0, 10001)
        target.chmod(0o440)
        with target.open("rb") as f:
            os.fsync(f.fileno())
    bundle(stage, manifest)
    sync(stage)
    # Caller holds the deployment lock: never replace an existing release.
    require(
        not destination.exists() and not destination.is_symlink(),
        "Release already exists",
    )
    os.rename(stage, destination)
    sync(ROOT)
    record_approval(manifest)
    return destination


def env(manifest):
    approved(manifest)
    return (
        "AIOPS_ML_IMAGE="
        + manifest["image"]
        + "\nAIOPS_ML_RELEASE_DIR="
        + str(ROOT / manifest["release_id"])
        + "\n"
    )


def image_check(manifest, folder, pull=True):
    if pull:
        settings = json.loads(
            command("docker", "info", "--format", "{{json .RegistryConfig}}")
        )
        require(
            settings.get("IndexConfigs", {}).get("ghcr.io", {}).get("Secure", True),
            "GHCR must use verified HTTPS",
        )
        command("docker", "pull", manifest["image"])
    info = json.loads(command("docker", "image", "inspect", manifest["image"]))[0]
    require(manifest["image"] in info.get("RepoDigests", []), "Pulled digest mismatch")
    labels = info["Config"].get("Labels") or {}
    require(
        labels.get("org.opencontainers.image.source")
        == "https://github.com/aliiios/aiops-pfs"
        and labels.get("org.opencontainers.image.revision")
        == manifest["source_commit"],
        "Image provenance mismatch",
    )
    require(
        info["Config"]["User"] == "10001:10001"
        and info["Config"]["Entrypoint"] == ["python", "-m", "ml.src.main"],
        "Worker image contract mismatch",
    )
    command(
        "docker",
        "run",
        "--rm",
        "--network=none",
        "--read-only",
        "--user=10001:10001",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "--pids-limit=128",
        "--cpus=2",
        "--memory=2g",
        "--memory-swap=2g",
        "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=64m,uid=10001,gid=10001",
        "-e",
        "OMP_NUM_THREADS=2",
        "-e",
        "OPENBLAS_NUM_THREADS=2",
        "-e",
        "MKL_NUM_THREADS=2",
        "--mount=type=bind,src=" + str(folder) + ",dst=/run/aiops-models,readonly",
        "--entrypoint=python",
        manifest["image"],
        "-B",
        "-c",
        "import hashlib,json; from pathlib import Path; "
        "from ml.src.main import build_runtime_engine; "
        'r=json.loads(Path("/run/aiops-models/registry.json").read_text()); '
        'c=Path("/app/ml/configs"); '
        'p=r["provenance"]; profiles=list(p["profiles"].values()) if "profiles" in p else [p]; '
        'assert all(hashlib.sha256((c/"baselines.json").read_bytes()).hexdigest()==v["baseline_config_sha256"] for v in profiles); '
        'assert all(hashlib.sha256((c/"forecast.json").read_bytes()).hexdigest()==v["forecast_config_sha256"] for v in profiles); '
        'build_runtime_engine(c,model_registry=Path("/run/aiops-models/registry.json"))',
        timeout=60,
    )


def runtime_contract(
    manifest, cgroup_root=Path("/sys/fs/cgroup"), proc_root=Path("/proc")
):
    info = json.loads(command("docker", "inspect", "aiops-ml-worker-1"))[0]
    h = info["HostConfig"]
    require(
        info["State"]["Running"] and info["Config"]["Image"] == manifest["image"],
        "Expected worker is not running",
    )
    require(
        info["Config"]["User"] == "10001:10001"
        and h["ReadonlyRootfs"]
        and h["NetworkMode"] == "host",
        "Worker isolation drift",
    )
    require(
        h["NanoCpus"] == 2000000000
        and h["Memory"] == 2147483648
        and h["MemorySwap"] == 2147483648
        and h["PidsLimit"] == 128,
        "Worker resource drift",
    )
    require(
        "ALL" in h["CapDrop"] and "no-new-privileges:true" in h["SecurityOpt"],
        "Worker privilege drift",
    )
    expected = {
        "/run/aiops-models": str(ROOT / manifest["release_id"]),
        "/run/ml-db/ca.crt": str(CREDS / "ca.crt"),
        "/run/ml-db/pgpass": str(CREDS / "pgpass"),
    }
    actual = {
        v["Destination"]: v["Source"]
        for v in info["Mounts"]
        if v["Type"] == "bind" and not v["RW"]
    }
    require(actual == expected, "Worker read-only mount drift")
    lines = (proc_root / str(info["State"]["Pid"]) / "cgroup").read_text().splitlines()
    group = next(line[3:] for line in lines if line.startswith("0::"))
    path = (cgroup_root / group.lstrip("/")).resolve(strict=True)
    require(
        path.is_relative_to(cgroup_root.resolve()) and path != cgroup_root.resolve(),
        "Unsafe worker cgroup",
    )
    quota, period = (path / "cpu.max").read_text().split()
    require(
        quota != "max" and int(period) > 0 and int(quota) / int(period) == 2,
        "Effective CPU cap drift",
    )
    for name, value in [
        ("memory.max", "2147483648"),
        ("memory.swap.max", "0"),
        ("pids.max", "128"),
    ]:
        require(
            (path / name).read_text().strip() == value, "Effective resource limit drift"
        )


def smoke(manifest):
    runtime_contract(manifest)
    with urllib.request.urlopen("http://10.10.1.2:9108/metrics", timeout=4) as f:
        text = f.read(1000000).decode()
    values = {
        line.split()[0]: float(line.split()[1])
        for line in text.splitlines()
        if line and not line.startswith("#") and len(line.split()) == 2
    }
    now = time.time()
    require(
        values.get("aiops_ml_ticks_total", 0) > 0
        and values.get("aiops_ml_failed_ticks_total", 1) == 0,
        "Successful ML tick required",
    )
    stamp = values.get("aiops_ml_last_processed_window_timestamp_seconds", 0)
    require(0 <= now - stamp <= 120, "Fresh committed ML window required")


def wait_smoke(manifest):
    until = time.monotonic() + 90
    while True:
        try:
            smoke(manifest)
            return
        except (OSError, ValueError):
            if time.monotonic() >= until:
                raise
            time.sleep(3)


def quiescent():
    # Hold the shared local scenario lock as well. Global probes/window approval
    # are supplied by Ansible; no remote locks or timer changes are invented.
    root = Path("/srv/aiops/data/host-runs")
    if root.exists():
        require(
            not any(
                p.is_dir()
                and (p / "run.started.ndjson").exists()
                and not (p / "run.finished.ndjson").exists()
                for p in root.iterdir()
            ),
            "Active host observation",
        )
    names = command("docker", "ps", "--format", "{{.Names}}").splitlines()
    require(
        not any("ml" in n.lower() and n != "aiops-ml-worker-1" for n in names),
        "Competing ML container",
    )
    managed = None
    if "aiops-ml-worker-1" in names:
        info = json.loads(command("docker", "inspect", "aiops-ml-worker-1"))[0]
        require(
            (STATE / "active.json").exists(), "Unknown existing worker; refuse adoption"
        )
        current = approved(read(STATE / "active.json"))
        require(
            info["Config"]["Image"] == current["image"]
            and info["Config"]["User"] == "10001:10001",
            "Existing worker drift",
        )
        require(
            info["Config"]["Labels"].get("com.docker.compose.project") == "aiops-ml",
            "Foreign worker project",
        )
        managed = info["Id"]
    for p in Path("/proc").iterdir():
        if not p.name.isdigit():
            continue
        try:
            args = (p / "cmdline").read_bytes().split(b"\0")
            if b"ml.src.main" in args:
                require(
                    managed and managed in (p / "cgroup").read_text(),
                    "Competing native ML worker",
                )
        except FileNotFoundError:
            continue


def restore(pending, boot=False):
    confirmed = STATE / "confirmed.json"
    if confirmed.exists() and read(confirmed).get("token") == pending["token"]:
        require(
            read(STATE / "active.json") == pending["candidate"],
            "Confirmed active-state mismatch",
        )
        (STATE / "pending.json").unlink()
        sync(STATE)
        return
    if not boot:
        command("systemctl", "stop", UNIT, timeout=120)
    old = pending.get("previous")
    if old:
        bundle(ROOT / old["release_id"], old)
        credentials(old)
        command(
            "docker", "image", "inspect", old["image"]
        )  # Cache required: no registry dependency.
        atomic(STATE / "active.env", env(old))
        atomic(STATE / "active.json", old)
        if not boot:
            command("systemctl", "start", UNIT)
            wait_smoke(old)
    else:
        # Initial activation has no N-1. Leave a stopped service and retain all models.
        command("systemctl", "disable", UNIT)
        (STATE / "active.env").unlink(missing_ok=True)
        (STATE / "active.json").unlink(missing_ok=True)
        sync(STATE)
    atomic(STATE / "previous.json", pending.get("previous_history"))
    atomic(STATE / "recovery.json", {"restored_previous": bool(old), "at": time.time()})
    (STATE / "pending.json").unlink()
    sync(STATE)


def apply(manifest, pull=True):
    require(
        not (STATE / "pending.json").exists(),
        "Interrupted deployment requires recovery",
    )
    require(
        read(STATE / "approvals" / (manifest["release_id"] + ".json")) == manifest,
        "Explicit staged image/registry approval required",
    )
    quiescent()
    folder = bundle(ROOT / manifest["release_id"], manifest)
    credentials(manifest)
    image_check(manifest, folder, pull=pull)
    previous = read(STATE / "active.json") if (STATE / "active.json").exists() else None
    if previous:
        bundle(ROOT / previous["release_id"], previous)
        credentials(previous)
        command("docker", "image", "inspect", previous["image"])
    pending = {
        "previous": previous,
        "candidate": manifest,
        "token": str(uuid4()),
        "previous_history": read(STATE / "previous.json")
        if (STATE / "previous.json").exists()
        else None,
    }
    atomic(STATE / "pending.json", pending)
    token = pending["token"]
    command(
        "systemd-run",
        "--unit=aiops-ml-rollback-" + token,
        "--on-active=300s",
        "--property=RuntimeMaxSec=480",
        "/usr/bin/python3",
        "-B",
        str(CONFIG / "ml_worker_release.py"),
        "recover",
    )
    try:
        command("systemctl", "stop", UNIT, timeout=120)
        atomic(STATE / "active.env", env(manifest))
        command("systemctl", "start", "aiops-ml-metrics-acl.service")
        command("systemctl", "start", UNIT)
        wait_smoke(manifest)
        atomic(STATE / "previous.json", previous)
        atomic(STATE / "active.json", manifest)
        command("systemctl", "enable", UNIT)
        atomic(STATE / "confirmed.json", {"token": token, "at": time.time()})
        (STATE / "pending.json").unlink()
        sync(STATE)
        command("systemctl", "stop", "aiops-ml-rollback-" + token + ".timer")
    except BaseException:
        if (STATE / "pending.json").exists():
            restore(pending)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=["stage", "validate", "apply", "recover", "recover-boot", "rollback"],
    )
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--manifest-sha256")
    parser.add_argument("--source", type=Path)
    args = parser.parse_args()
    require(
        socket.gethostname().split(".")[0] == "node1" and os.geteuid() == 0,
        "root on node1 only",
    )
    require(
        STATE.is_dir()
        and not STATE.is_symlink()
        and STATE.stat().st_uid == 0
        and not STATE.stat().st_mode & 0o077,
        "Private root-owned state required",
    )
    if args.action in ("apply", "rollback"):
        require(
            not (STATE / "pending.json").exists(),
            "Interrupted deployment requires recovery",
        )
        # The boot unit takes this same lock: start it before acquiring it.
        command("systemctl", "start", "aiops-ml-boot-recovery.service")
    with (STATE / "lock").open("a") as lock:
        fcntl.flock(
            lock,
            fcntl.LOCK_EX
            if args.action in ("recover", "recover-boot")
            else fcntl.LOCK_EX | fcntl.LOCK_NB,
        )
        if args.action in ("recover", "recover-boot"):
            if (STATE / "pending.json").exists():
                restore(
                    read(STATE / "pending.json"), boot=args.action == "recover-boot"
                )
            return
        with SCENARIO.open("a") as scenario:
            fcntl.flock(scenario, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if args.action == "rollback":
                old = read(STATE / "previous.json")
                require(old is not None, "No N-1 release")
                quiescent()
                apply(approved(old), pull=False)
                return
            require(
                args.manifest and digest(args.manifest) == args.manifest_sha256,
                "Pinned operator manifest required",
            )
            manifest = approved(read(args.manifest))
            if args.action == "stage":
                publish(args.source, manifest)
            elif args.action == "validate":
                bundle(ROOT / manifest["release_id"], manifest)
                credentials(manifest)
            elif args.action == "apply":
                apply(manifest)


if __name__ == "__main__":
    main()
