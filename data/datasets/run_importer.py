"""Parse and validate experimental run metadata from CloudLab."""

import argparse
import json
import re

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID


UNKNOWN_CONFIG_HASH = "unknown"

STATUS_MAP = {
    "completed": "done",
    "failed_or_interrupted": "aborted",
}


class RunImportError(ValueError):
    """Invalid experimental run metadata."""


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
    """Read exactly one JSON object from an NDJSON file."""

    try:
        lines = [
            line
            for line in path.read_text(
                encoding="utf-8"
            ).splitlines()
            if line.strip()
        ]

        if len(lines) != 1:
            raise RunImportError(
                f"{path}: expected exactly one JSON record"
            )

        record = json.loads(lines[0])

    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RunImportError(
            f"Cannot read {path}: {exc}"
        ) from exc

    if not isinstance(record, dict):
        raise RunImportError(
            f"{path}: expected a JSON object"
        )

    return record


def require_text(record: dict, field: str) -> str:
    value = record.get(field)

    if not isinstance(value, str) or not value.strip():
        raise RunImportError(
            f"Missing or invalid field: {field}"
        )

    return value


def parse_uuid(value: str) -> str:
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise RunImportError(
            f"Invalid run UUID: {value}"
        ) from exc


def parse_utc(value: str) -> datetime:
    try:
        timestamp = datetime.fromisoformat(
            value.replace("Z", "+00:00")
        )
    except (ValueError, AttributeError) as exc:
        raise RunImportError(
            f"Invalid timestamp: {value}"
        ) from exc

    if timestamp.utcoffset() != timedelta(0):
        raise RunImportError(
            f"Timestamp must use UTC: {value}"
        )

    return timestamp


def parse_config_hash(record: dict) -> str:
    value = record.get("config_hash")

    if value is None:
        return UNKNOWN_CONFIG_HASH

    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9a-fA-F]{64}", value
    ):
        raise RunImportError(
            "config_hash must be a SHA256 hexadecimal digest"
        )

    return value.lower()


def parse_expected_symptoms(record: dict) -> list[str]:
    value = record.get("expected_symptoms", [])

    if not isinstance(value, list) or not all(
        isinstance(item, str) and item.strip()
        for item in value
    ):
        raise RunImportError(
            "expected_symptoms must be a list of strings"
        )

    return value


def parse_run_directory(run_dir: Path) -> ExperimentRun:
    """Parse the start record and optional completion record."""

    run_dir = Path(run_dir)

    started = read_record(
        run_dir / "run.started.ndjson"
    )

    run_id = parse_uuid(
        require_text(started, "run_id")
    )

    if run_id != parse_uuid(run_dir.name):
        raise RunImportError(
            "Run UUID does not match directory name"
        )

    if started.get("status") != "running":
        raise RunImportError(
            "Start record must have running status"
        )

    target_id = require_text(started, "target_id")
    scenario = require_text(started, "scenario")

    start_utc = parse_utc(
        require_text(started, "start_utc")
    )

    config_hash = parse_config_hash(started)
    symptoms = parse_expected_symptoms(started)

    finished_path = run_dir / "run.finished.ndjson"

    status = "running"
    end_utc = None

    if finished_path.exists():
        finished = read_record(finished_path)

        finished_id = parse_uuid(
            require_text(finished, "run_id")
        )

        if finished_id != run_id:
            raise RunImportError(
                "Start and finish run IDs differ"
            )

        source_status = require_text(
            finished, "status"
        )

        if source_status not in STATUS_MAP:
            raise RunImportError(
                f"Unknown completion status: {source_status}"
            )

        status = STATUS_MAP[source_status]

        end_utc = parse_utc(
            require_text(finished, "end_utc")
        )

        if end_utc <= start_utc:
            raise RunImportError(
                "Run end must be after its start"
            )

        duration = finished.get("duration_s")
        exit_code = finished.get("exit_code")

        if type(duration) is not int or duration <= 0:
            raise RunImportError(
                "Invalid duration_s"
            )

        if type(exit_code) is not int or exit_code < 0:
            raise RunImportError(
                "Invalid exit_code"
            )

        elapsed = (
            end_utc - start_utc
        ).total_seconds()

        # Separate shell timestamp calls may differ slightly.
        if abs(elapsed - duration) > 5:
            raise RunImportError(
                "Duration does not match timestamps"
            )

        if status == "done" and exit_code != 0:
            raise RunImportError(
                "Completed run has non-zero exit code"
            )

    return ExperimentRun(
        run_id=run_id,
        target_id=target_id,
        scenario=scenario,
        start_utc=start_utc,
        end_utc=end_utc,
        expected_symptoms=symptoms,
        status=status,
        config_hash=config_hash,
    )


def scan_runs(
    root: Path,
) -> tuple[list[ExperimentRun], list[str]]:
    """Return valid runs and errors without database writes."""

    runs = []
    errors = []

    for run_dir in sorted(Path(root).iterdir()):

        if not run_dir.is_dir():
            continue

        try:
            run = parse_run_directory(run_dir)
            runs.append(run)

        except RunImportError as exc:
            errors.append(f"{run_dir.name}: {exc}")

    runs.sort(key=lambda run: (
        run.start_utc,
        run.run_id,
    ))

    return runs, errors


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Preview experimental run imports"
    )

    parser.add_argument(
        "runs_dir",
        type=Path,
        help="Directory containing experimental runs",
    )

    args = parser.parse_args()

    runs, errors = scan_runs(args.runs_dir)

    print(json.dumps(
        {
            "valid_records": len(runs),
            "errors": errors,
            "runs": [
                asdict(run)
                for run in runs
            ],
        },
        indent=2,
        default=lambda value: value.isoformat(),
    ))

    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
