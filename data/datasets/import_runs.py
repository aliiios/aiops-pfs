"""Import validated CloudLab experimental runs into PostgreSQL."""

import argparse
import json

from collections import Counter
from dataclasses import asdict
from pathlib import Path

import psycopg

from data.datasets.run_importer import (
    scan_runs,
    UNKNOWN_CONFIG_HASH,
)

from data.datasets.run_repository import (
    RunRepository,
    RunConflictError,
)


def main() -> int:

    parser = argparse.ArgumentParser(
        description="Import experimental runs into PostgreSQL"
    )

    parser.add_argument(
        "runs_dir",
        type=Path,
        help="Directory containing run metadata",
    )

    parser.add_argument(
        "--apply",
        action="store_true",
        help="Persist validated runs into PostgreSQL",
    )

    args = parser.parse_args()

    runs, errors = scan_runs(args.runs_dir)

    summary = {
        "mode": "apply" if args.apply else "dry-run",
        "validated_runs": len(runs),
        "status_counts": dict(
            Counter(run.status for run in runs)
        ),
        "unknown_config_hashes": sum(
            run.config_hash == UNKNOWN_CONFIG_HASH
            for run in runs
        ),
        "errors": errors,
    }

    print(json.dumps(summary, indent=2))

    if errors:
        print(
            "ERROR: Invalid run metadata. "
            "No database changes applied."
        )
        return 1

    if not runs:
        print("No runs available for import")
        return 0

    if not args.apply:
        print("PASS: Dry-run completed")
        return 0

    try:

        with psycopg.connect(
            autocommit=True,
            connect_timeout=5,
            options="-c timezone=UTC",
        ) as connection:

            repository = RunRepository(connection)

            result = repository.upsert_many(runs)

        print(json.dumps(
            {
                "event": "runs_committed",
                **asdict(result),
            },
            indent=2,
        ))

        return 0

    except (psycopg.Error, RunConflictError) as exc:

        print(
            f"ERROR: Import failed: "
            f"{type(exc).__name__}: {exc}"
        )

        return 1


if __name__ == "__main__":
    raise SystemExit(main())
