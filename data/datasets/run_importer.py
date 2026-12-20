
"""Parse and validate experimental run metadata."""

import json
import re

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID


UNKNOWN_CONFIG_HASH = "unknown"

STATUS_MAP = {
    "completed": "done",
    "failed_or_interrupted": "aborted",
}


@dataclass(frozen=True)
class ExperimentRun:
    run_id: str
    target_id: str
    scenario: str
    start_utc: datetime
    end_utc: datetime | None
    expected_symptoms: list[str]
    status: str
    config_hash: str


def read_record(path: Path) -> dict:
    lines = [
        line.strip()
        for line in path.read_text(
            encoding="utf-8"
        ).splitlines()
        if line.strip()
    ]

    if len(lines) != 1:
        raise ValueError(
            f"{path}: expected exactly one JSON record"
        )

    try:
        record = json.loads(lines[0])
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"{path}: invalid JSON"
        ) from exc

    if not isinstance(record, dict):
        raise ValueError(
            f"{path}: expected a JSON object"
        )

    return record


def require_text(value, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Invalid {field}")

    return value.strip()


def parse_uuid(value) -> str:
    value = require_text(value, "run_id")

    try:
        return str(UUID(value))
    except ValueError as exc:
        raise ValueError(
            f"Invalid run_id: {value}"
        ) from exc


def parse_utc(value, field: str = "timestamp") -> datetime:
    value = require_text(value, field)

    try:
        timestamp = datetime.fromisoformat(
            value.replace("Z", "+00:00")
        )
    except ValueError as exc:
        raise ValueError(
            f"Invalid timestamp for {field}"
        ) from exc

    if (
        timestamp.tzinfo is None
        or timestamp.utcoffset() != timedelta(0)
    ):
        raise ValueError(
            f"{field} must use UTC"
        )

    return timestamp


def parse_config_hash(value) -> str:
    if value is None or value == UNKNOWN_CONFIG_HASH:
        return UNKNOWN_CONFIG_HASH

    if not isinstance(value, str):
        raise ValueError("Invalid config_hash")

    if not re.fullmatch(r"[0-9a-fA-F]{64}", value):
        raise ValueError(
            "config_hash must be a SHA-256 digest"
        )

    return value.lower()


def parse_expected_symptoms(value) -> list[str]:
    if value is None:
        return []

    if not isinstance(value, list):
        raise ValueError(
            "expected_symptoms must be a list"
        )

    return [
        require_text(item, "expected_symptom")
        for item in value
    ]


def parse_run_directory(run_dir: Path) -> ExperimentRun:
    run_dir = Path(run_dir)

    started_path = run_dir / "run.started.ndjson"
    finished_path = run_dir / "run.finished.ndjson"

    started = read_record(started_path)

    run_id = parse_uuid(started.get("run_id"))

    if run_dir.name != run_id:
        raise ValueError(
            "Run directory does not match run_id"
        )

    if started.get("status") != "running":
        raise ValueError(
            "Started record must have running status"
        )

    target_id = require_text(
        started.get("target_id"),
        "target_id",
    )

    scenario = require_text(
        started.get("scenario"),
        "scenario",
    )

    start_utc = parse_utc(
        started.get("start_utc"),
        "start_utc",
    )

    config_hash = parse_config_hash(
        started.get("config_hash")
    )

    expected_symptoms = parse_expected_symptoms(
        started.get("expected_symptoms")
    )

    status = "running"
    end_utc = None

    if finished_path.exists():
        finished = read_record(finished_path)

        if parse_uuid(finished.get("run_id")) != run_id:
            raise ValueError(
                "Finished record has a different run_id"
            )

        raw_status = finished.get("status")

        if raw_status not in STATUS_MAP:
            raise ValueError(
                f"Unknown finished status: {raw_status}"
            )

        status = STATUS_MAP[raw_status]

        end_utc = parse_utc(
            finished.get("end_utc"),
            "end_utc",
        )

        if end_utc <= start_utc:
            raise ValueError(
                "end_utc must be after start_utc"
            )

        duration_s = finished.get("duration_s")

        if (
            type(duration_s) is not int
            or duration_s <= 0
        ):
            raise ValueError(
                "duration_s must be a positive integer"
            )

        elapsed_s = (
            end_utc - start_utc
        ).total_seconds()

        if abs(elapsed_s - duration_s) > 5:
            raise ValueError(
                "duration_s does not match timestamps"
            )

        if "exit_code" not in finished:
            raise ValueError("Missing exit_code")

        exit_code = finished["exit_code"]

        # An interrupted run may have an unknown exit code.
        # A completed run must always have a known exit code.
        if exit_code is None:
            if status != "aborted":
                raise ValueError(
                    "Only aborted runs may have null exit_code"
                )
        elif (
            type(exit_code) is not int
            or exit_code < 0
        ):
            raise ValueError(
                "Invalid exit_code"
            )

        if status == "done" and exit_code != 0:
            raise ValueError(
                "Completed runs must have exit_code 0"
            )

        finished_hash = parse_config_hash(
            finished.get("config_hash")
        )

        if finished_hash != UNKNOWN_CONFIG_HASH:
            if config_hash not in (
                UNKNOWN_CONFIG_HASH,
                finished_hash,
            ):
                raise ValueError(
                    "Started and finished config_hash mismatch"
                )

            config_hash = finished_hash

    return ExperimentRun(
        run_id=run_id,
        target_id=target_id,
        scenario=scenario,
        start_utc=start_utc,
        end_utc=end_utc,
        expected_symptoms=expected_symptoms,
        status=status,
        config_hash=config_hash,
    )


def scan_runs(
    runs_dir: Path,
) -> tuple[list[ExperimentRun], list[str]]:
    runs_dir = Path(runs_dir)

    if not runs_dir.is_dir():
        raise ValueError(
            f"Runs directory not found: {runs_dir}"
        )

    runs = []
    errors = []

    for run_dir in sorted(runs_dir.iterdir()):
        if not run_dir.is_dir():
            continue

        try:
            runs.append(
                parse_run_directory(run_dir)
            )
        except (ValueError, OSError) as exc:
            errors.append(
                f"{run_dir.name}: {exc}"
            )

    return runs, errors
