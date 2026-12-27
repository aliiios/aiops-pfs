"""Validate atomically synchronized run metadata and import it transactionally."""

import argparse
import fcntl
import hashlib
import json
import os
import shutil
import time
import tempfile

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import psycopg

from data.datasets.run_importer import (
    UNKNOWN_CONFIG_HASH,
    parse_run_directory,
)
from data.datasets.run_repository import (
    RunConflictError,
    RunRepository,
)


METADATA_FILES = (
    "run.started.ndjson",
    "run.finished.ndjson",
    "config.json",
    "timeline.ndjson",
)
MAX_METADATA_FILE_BYTES = 2 * 1024 * 1024


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def timestamp(value: datetime) -> float:
    return value.timestamp()


def log(event: str, **fields) -> None:
    print(json.dumps({"event": event, **fields}, sort_keys=True), flush=True)


def load_sync_state(path: Path) -> dict | None:
    state_path = path / ".sync-state.json"
    if not state_path.is_file() or state_path.is_symlink():
        return None

    try:
        value = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None

    if (
        not isinstance(value, dict)
        or value.get("version") != 1
        or value.get("state") not in {"syncing", "complete"}
        or not isinstance(value.get("sync_id"), str)
        or not value["sync_id"].strip()
        or type(value.get("run_directory_count")) is not int
        or value["run_directory_count"] < 0
    ):
        return None

    if value["state"] == "complete":
        completed = value.get("completed_at")
        if not isinstance(completed, str):
            return None
        try:
            parsed = datetime.fromisoformat(completed.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None or parsed.utcoffset().total_seconds() != 0:
            return None

    return value


def run_directories(root: Path) -> list[Path]:
    result = []
    for child in root.iterdir():
        if not child.is_dir() or child.is_symlink() or child.name.startswith("."):
            continue
        try:
            if str(UUID(child.name)) == child.name.lower():
                result.append(child)
        except ValueError:
            continue
    return sorted(result)


def metadata_digest(run_dir: Path) -> str:
    digest = hashlib.sha256()
    for name in METADATA_FILES:
        path = run_dir / name
        if not path.exists():
            continue
        if path.is_symlink():
            digest.update(name.encode("utf-8") + b"\0symlink\0")
            continue
        if not path.is_file():
            digest.update(name.encode("utf-8") + b"\0not-file\0")
            continue
        size = path.stat().st_size
        digest.update(name.encode("utf-8") + b"\0" + str(size).encode() + b"\0")
        if size > MAX_METADATA_FILE_BYTES:
            continue
        digest.update(name.encode("utf-8") + b"\0")
        with path.open("rb") as source:
            for block in iter(lambda: source.read(65536), b""):
                digest.update(block)
    return digest.hexdigest()


def validate_complete_run(run_dir: Path):
    finished = run_dir / "run.finished.ndjson"
    if not finished.exists():
        return None

    for name in METADATA_FILES:
        path = run_dir / name
        if path.exists():
            if path.is_symlink() or not path.is_file():
                raise ValueError("metadata_not_regular_file")
            if path.stat().st_size > MAX_METADATA_FILE_BYTES:
                raise ValueError("metadata_file_too_large")

    run = parse_run_directory(run_dir)
    config = run_dir / "config.json"

    if config.exists() and run.config_hash != UNKNOWN_CONFIG_HASH:
        actual = hashlib.sha256(config.read_bytes()).hexdigest()
        if actual != run.config_hash:
            raise ValueError("config_hash_mismatch")

    return run


def quarantine_copy(
    run_dir: Path,
    quarantine_root: Path,
    sync_id: str,
    reason: str,
    observed_at: datetime,
) -> bool:
    digest = metadata_digest(run_dir)
    target = quarantine_root / f"{run_dir.name}-{digest[:16]}"
    if target.exists():
        return False

    target.mkdir(parents=True, mode=0o700)
    for name in METADATA_FILES:
        source = run_dir / name
        if (
            source.is_file()
            and not source.is_symlink()
            and source.stat().st_size <= MAX_METADATA_FILE_BYTES
        ):
            shutil.copyfile(source, target / name)
    (target / "quarantine.json").write_text(
        json.dumps({
            "reason_code": reason,
            "sync_id": sync_id,
            "observed_at": observed_at.isoformat().replace("+00:00", "Z"),
        }, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.chmod(target / "quarantine.json", 0o600)
    return True


def write_metrics(path: Path, values: dict[str, int | float]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
    temp_path = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    content = "".join(
        f"{name} {value}\n"
        for name, value in sorted(values.items())
    )
    fd = os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as target:
            target.write(content)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temp_path, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except Exception:
        try:
            temp_path.unlink()
        except FileNotFoundError:
            pass
        raise


def existing_metric(path: Path, name: str) -> float:
    try:
        for line in path.read_text(encoding="ascii").splitlines():
            metric, separator, value = line.partition(" ")
            if metric == name and separator:
                return float(value)
    except (OSError, UnicodeError, ValueError):
        pass
    return 0.0


def database_kwargs() -> dict:
    required = ("PGHOST", "PGPORT", "PGDATABASE", "PGUSER", "PGPASSWORD")
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        raise ValueError("database_environment_missing")
    return {
        "host": os.environ["PGHOST"],
        "port": os.environ["PGPORT"],
        "dbname": os.environ["PGDATABASE"],
        "user": os.environ["PGUSER"],
        "password": os.environ["PGPASSWORD"],
        "connect_timeout": 5,
        "options": "-c timezone=UTC",
    }


def import_with_retries(
    runs: list,
    *,
    attempts: int = 3,
    retry_delay_s: float = 1.0,
    connect=psycopg.connect,
):
    if not runs:
        return None
    if type(attempts) is not int or not 1 <= attempts <= 5:
        raise ValueError("attempts must be between 1 and 5")
    if retry_delay_s < 0:
        raise ValueError("retry delay must not be negative")
    kwargs = database_kwargs()
    last_error = None
    for attempt in range(attempts):
        try:
            with connect(**kwargs, autocommit=True) as connection:
                database = connection.execute(
                    "SELECT current_database(), current_user"
                ).fetchone()
                if database is None:
                    raise psycopg.OperationalError("database_identity_unavailable")
                if database != (
                    os.environ["PGDATABASE"],
                    os.environ["PGUSER"],
                ):
                    raise ValueError("database_identity_mismatch")
                return RunRepository(connection).upsert_many(runs)
        except psycopg.Error as exc:
            last_error = exc
            if attempt + 1 < attempts:
                time.sleep(retry_delay_s * (2**attempt))
    raise RuntimeError(type(last_error).__name__) from None


def copy_run_snapshot(source_dir: Path, snapshot_dir: Path) -> None:
    """Copy one run and reject a partial or changing metadata snapshot."""
    source_digest = metadata_digest(source_dir)
    snapshot_dir.mkdir(mode=0o700)
    for name in METADATA_FILES:
        source = source_dir / name
        destination = snapshot_dir / name
        if source.is_symlink():
            destination.symlink_to(source.resolve())
        elif source.is_file():
            shutil.copyfile(source, destination)

    if (
        metadata_digest(source_dir) != source_digest
        or metadata_digest(snapshot_dir) != source_digest
    ):
        raise ValueError("sync_snapshot_integrity_mismatch")


def process_once(
    runs_root: Path,
    quarantine_root: Path,
    metrics_file: Path,
    *,
    attempts: int = 3,
    retry_delay_s: float = 1.0,
    connect=psycopg.connect,
) -> int:
    observed_at = utc_now()
    runs_root = Path(runs_root)
    quarantine_root = Path(quarantine_root)
    metrics_file = Path(metrics_file)
    runs_resolved = runs_root.resolve(strict=True)
    quarantine_resolved = quarantine_root.resolve(strict=False)
    if quarantine_resolved == runs_resolved or runs_resolved in quarantine_resolved.parents:
        raise ValueError("quarantine_must_not_be_inside_staging")
    state = load_sync_state(runs_root)
    previous_sync = existing_metric(
        metrics_file,
        "aiops_ground_truth_sync_last_complete_timestamp_seconds",
    )
    common = {
        "aiops_ground_truth_sync_complete": 0,
        "aiops_ground_truth_import_ready_runs": 0,
        "aiops_ground_truth_import_pending_runs": 0,
        "aiops_ground_truth_import_backlog_runs": 0,
        "aiops_ground_truth_import_quarantined_runs": 0,
        "aiops_ground_truth_import_inserted": 0,
        "aiops_ground_truth_import_updated": 0,
        "aiops_ground_truth_import_unchanged": 0,
        "aiops_ground_truth_import_error": 0,
        "aiops_ground_truth_import_last_attempt_timestamp_seconds": timestamp(observed_at),
        "aiops_ground_truth_sync_last_complete_timestamp_seconds": previous_sync,
        "aiops_ground_truth_sync_age_seconds": (
            max(0, timestamp(observed_at) - previous_sync)
            if previous_sync
            else 0
        ),
        "aiops_ground_truth_import_last_success_timestamp_seconds": existing_metric(
            metrics_file,
            "aiops_ground_truth_import_last_success_timestamp_seconds",
        ),
    }

    if state is None or state["state"] != "complete":
        write_metrics(metrics_file, common)
        log("ground_truth_import_skipped", reason="sync_incomplete")
        return 0

    with tempfile.TemporaryDirectory(
        prefix="aiops-ground-truth-generation-"
    ) as snapshot_name:
        snapshot_root = Path(snapshot_name)
        directories = run_directories(runs_root)
        try:
            for source_dir in directories:
                copy_run_snapshot(
                    source_dir,
                    snapshot_root / source_dir.name,
                )
        except (OSError, ValueError):
            write_metrics(metrics_file, common)
            log("ground_truth_import_skipped", reason="sync_snapshot_invalid")
            return 0

        current_state = load_sync_state(runs_root)
        if current_state != state:
            write_metrics(metrics_file, common)
            log("ground_truth_import_skipped", reason="sync_generation_changed")
            return 0
        directories = run_directories(snapshot_root)
        if len(directories) != state["run_directory_count"]:
            write_metrics(metrics_file, common)
            log("ground_truth_import_skipped", reason="sync_inventory_mismatch")
            return 0

        common["aiops_ground_truth_sync_complete"] = 1
        completed = datetime.fromisoformat(
            state["completed_at"].replace("Z", "+00:00")
        )
        common["aiops_ground_truth_sync_last_complete_timestamp_seconds"] = (
            timestamp(completed)
        )
        common["aiops_ground_truth_sync_age_seconds"] = max(
            0,
            timestamp(observed_at) - timestamp(completed),
        )
        quarantine_root.mkdir(parents=True, exist_ok=True, mode=0o700)

        valid_runs = []
        pending = 0
        quarantined = 0
        quarantine_failed = False
        for run_dir in directories:
            if not (run_dir / "run.finished.ndjson").exists():
                pending += 1
                continue
            try:
                run = validate_complete_run(run_dir)
                if run is not None:
                    valid_runs.append(run)
            except (OSError, ValueError) as exc:
                try:
                    created = quarantine_copy(
                        run_dir,
                        quarantine_root,
                        state["sync_id"],
                        type(exc).__name__,
                        observed_at,
                    )
                    quarantined += int(created)
                except (OSError, ValueError):
                    quarantine_failed = True

        if quarantine_failed:
            common["aiops_ground_truth_import_error"] = 1
            common["aiops_ground_truth_import_quarantined_runs"] = quarantined
            common["aiops_ground_truth_import_backlog_runs"] = len(valid_runs) + pending
            write_metrics(metrics_file, common)
            log("ground_truth_import_failed", error_type="quarantine_write_failed")
            return 1

        common["aiops_ground_truth_import_ready_runs"] = len(valid_runs)
        common["aiops_ground_truth_import_pending_runs"] = pending
        common["aiops_ground_truth_import_quarantined_runs"] = quarantined
        common["aiops_ground_truth_import_backlog_runs"] = len(valid_runs) + pending

        try:
            result = (
                import_with_retries(
                    valid_runs,
                    attempts=attempts,
                    retry_delay_s=retry_delay_s,
                    connect=connect,
                )
                if valid_runs
                else None
            )
        except (psycopg.Error, RunConflictError, RuntimeError, ValueError) as exc:
            common["aiops_ground_truth_import_error"] = 1
            write_metrics(metrics_file, common)
            log(
                "ground_truth_import_failed",
                error_type=type(exc).__name__,
                ready_runs=len(valid_runs),
                pending_runs=pending,
                quarantined_runs=quarantined,
                backlog_runs=len(valid_runs) + pending,
            )
            return 1

        if result is not None:
            common["aiops_ground_truth_import_inserted"] = result.inserted
            common["aiops_ground_truth_import_updated"] = result.updated
            common["aiops_ground_truth_import_unchanged"] = result.unchanged
        common["aiops_ground_truth_import_backlog_runs"] = pending
        common["aiops_ground_truth_import_last_success_timestamp_seconds"] = timestamp(utc_now())
        write_metrics(metrics_file, common)
        log(
            "ground_truth_import_succeeded",
            ready_runs=len(valid_runs),
            pending_runs=pending,
            quarantined_runs=quarantined,
            inserted=common["aiops_ground_truth_import_inserted"],
            updated=common["aiops_ground_truth_import_updated"],
            unchanged=common["aiops_ground_truth_import_unchanged"],
            backlog_runs=pending,
        )
        return 0


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate and transactionally import completed run metadata"
    )
    parser.add_argument("--runs-dir", type=Path, required=True)
    parser.add_argument("--quarantine-dir", type=Path, required=True)
    parser.add_argument("--metrics-file", type=Path, required=True)
    parser.add_argument("--lock-file", type=Path, required=True)
    parser.add_argument("--attempts", type=int, default=3)
    parser.add_argument("--retry-delay-s", type=float, default=1.0)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = create_parser().parse_args(argv)
    args.lock_file.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
    with args.lock_file.open("a", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log("ground_truth_import_skipped", reason="already_running")
            return 0

        try:
            return process_once(
                args.runs_dir,
                args.quarantine_dir,
                args.metrics_file,
                attempts=args.attempts,
                retry_delay_s=args.retry_delay_s,
            )
        except (OSError, ValueError) as exc:
            log("ground_truth_import_failed", error_type=type(exc).__name__)
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
