"""Push only complete-run metadata to the private node-0 staging area."""

import argparse
import fcntl
import json
import os
import re
import subprocess
import tempfile
import time

from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4


REMOTE_PATH = re.compile(
    r"(?:[A-Za-z0-9_.-]+@)?[A-Za-z0-9_.-]+:/[A-Za-z0-9_./-]+/?\Z"
)
REMOTE_STAGING = "/srv/aiops/m2/ground-truth/incoming"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def validate_destination(value: str) -> str:
    if not REMOTE_PATH.fullmatch(value):
        raise ValueError("destination must be a restricted user@host:/absolute/path")
    remote_path = value.split(":", 1)[1]
    if any(part in {".", ".."} for part in remote_path.split("/")):
        raise ValueError("destination path must not contain dot segments")
    if remote_path.rstrip("/") != REMOTE_STAGING:
        raise ValueError("destination must be the dedicated M2 incoming directory")

    return value.rstrip("/") + "/"


def source_run_directory_count(source: Path) -> int:
    count = 0
    for child in source.iterdir():
        if not child.is_dir() or child.is_symlink():
            continue
        try:
            if str(UUID(child.name)) == child.name.lower():
                count += 1
        except ValueError:
            continue
    return count


def run_rsync(command: list[str], attempts: int, retry_delay_s: float) -> None:
    """Run rsync with bounded retries and never echo command output."""
    last_error = None

    for attempt in range(attempts):
        try:
            subprocess.run(
                command,
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
        except (OSError, subprocess.CalledProcessError) as exc:
            last_error = exc
            if attempt + 1 < attempts:
                time.sleep(retry_delay_s * (2**attempt))

    raise RuntimeError(type(last_error).__name__) from None


def rsync_common() -> list[str]:
    return [
        "rsync",
        "--recursive",
        "--times",
        "--safe-links",
        "--partial",
        "--partial-dir=.rsync-partial",
        "--delay-updates",
        "--prune-empty-dirs",
        "--timeout=30",
        "--contimeout=10",
        "--protect-args",
        "-e",
        "ssh -o BatchMode=yes -o ConnectTimeout=10",
    ]


def metadata_rsync_command(source: Path, destination: str) -> list[str]:
    return rsync_common() + [
        "--include=*/",
        "--include=run.started.ndjson",
        "--include=run.finished.ndjson",
        "--include=config.json",
        "--include=timeline.ndjson",
        "--exclude=*",
        str(source) + "/",
        destination,
    ]


def push_state(
    destination: str,
    state: str,
    sync_id: str,
    started_at: str,
    run_directory_count: int,
    attempts: int,
    retry_delay_s: float,
) -> None:
    payload = {
        "version": 1,
        "state": state,
        "sync_id": sync_id,
        "started_at": started_at,
        "completed_at": utc_now() if state == "complete" else None,
        "run_directory_count": run_directory_count,
    }

    with tempfile.TemporaryDirectory(prefix="aiops-m2-sync-") as temp:
        state_path = Path(temp) / ".sync-state.json"
        state_path.write_text(
            json.dumps(payload, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.chmod(state_path, 0o600)
        command = rsync_common() + [
            str(state_path),
            destination + ".sync-state.json",
        ]
        run_rsync(command, attempts, retry_delay_s)


def sync_metadata(
    source: Path,
    destination: str,
    *,
    attempts: int = 3,
    retry_delay_s: float = 1.0,
) -> dict:
    source = Path(source)

    if source.is_symlink() or not source.is_dir():
        raise ValueError("source must be a real directory")
    if type(attempts) is not int or attempts < 1 or attempts > 5:
        raise ValueError("attempts must be between 1 and 5")
    if retry_delay_s < 0:
        raise ValueError("retry delay must not be negative")

    remote = validate_destination(destination)
    run_count = source_run_directory_count(source)
    sync_id = str(uuid4())
    started_at = utc_now()

    push_state(
        remote,
        "syncing",
        sync_id,
        started_at,
        run_count,
        attempts,
        retry_delay_s,
    )

    command = metadata_rsync_command(source, remote)
    run_rsync(command, attempts, retry_delay_s)

    push_state(
        remote,
        "complete",
        sync_id,
        started_at,
        run_count,
        attempts,
        retry_delay_s,
    )

    return {
        "event": "metadata_sync_complete",
        "sync_id": sync_id,
        "run_directory_count": run_count,
        "completed_at": utc_now(),
    }


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Push only run metadata to the private M2 staging area"
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=Path("/srv/aiops/data/runs"),
    )
    parser.add_argument(
        "--destination",
        default=os.environ.get("AIOPS_GROUND_TRUTH_DESTINATION"),
    )
    parser.add_argument(
        "--lock-file",
        type=Path,
        default=Path("/run/lock/aiops-m2-ground-truth-sync.lock"),
    )
    parser.add_argument("--attempts", type=int, default=3)
    parser.add_argument("--retry-delay-s", type=float, default=1.0)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = create_parser().parse_args(argv)
    if not args.destination:
        print(json.dumps({"event": "metadata_sync_failed", "reason": "destination_unconfigured"}))
        return 2

    args.lock_file.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
    with args.lock_file.open("a", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(json.dumps({"event": "metadata_sync_skipped", "reason": "already_running"}))
            return 0

        try:
            result = sync_metadata(
                args.source,
                args.destination,
                attempts=args.attempts,
                retry_delay_s=args.retry_delay_s,
            )
        except (OSError, RuntimeError, ValueError) as exc:
            print(json.dumps({
                "event": "metadata_sync_failed",
                "error_type": type(exc).__name__,
            }))
            return 1

        print(json.dumps(result, sort_keys=True))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
