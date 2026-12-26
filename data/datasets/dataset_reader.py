"""Read consistent ML dataset snapshots from PostgreSQL."""

import argparse
import json

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Sequence

import psycopg

from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row

from data.datasets.run_importer import (
    ExperimentRun,
    parse_utc,
)

from data.datasets.window_labeler import (
    FeatureWindow,
    label_windows,
)


SCHEMA_VERSION = 1


METRIC_COLUMNS = (
    "cpu_pct",
    "ram_pct",
    "disk_pct",
    "net_rx_Bps",
    "net_tx_Bps",
    "net_err_ps",
    "uptime_s",
    "latency_ms",
    "err_pct",
    "availability",
)


class DatasetReadError(ValueError):
    """Invalid or inconsistent dataset source data."""


@dataclass(frozen=True)
class FeatureRecord:
    """A feature row following the SQL/ML v1 contract."""

    target_id: str
    window_end: datetime
    metrics: dict[str, float | int | None]
    counts: dict[str, Any]
    quality: str
    schema_version: int
    ingested_at: datetime

    def as_window(self) -> FeatureWindow:

        return FeatureWindow(
            target_id=self.target_id,
            window_end=self.window_end,
            quality=self.quality,
        )


@dataclass(frozen=True)
class DatasetSnapshot:
    """Consistent database snapshot for dataset preparation."""

    captured_at: datetime
    start_utc: datetime
    end_utc: datetime
    target_ids: tuple[str, ...]
    features: list[FeatureRecord]
    runs: list[ExperimentRun]


def normalize_utc(value: datetime) -> datetime:

    if value.utcoffset() is None:
        raise DatasetReadError(
            "Timezone-aware timestamp required"
        )

    return value.astimezone(timezone.utc)


def validate_bounds(
    start_utc: datetime,
    end_utc: datetime,
) -> None:

    for value in (start_utc, end_utc):

        if value.utcoffset() != timedelta(0):
            raise DatasetReadError(
                "Dataset boundaries must use UTC"
            )

        if value.second != 0 or value.microsecond != 0:
            raise DatasetReadError(
                "Dataset boundaries must align to UTC minutes"
            )

    if end_utc <= start_utc:
        raise DatasetReadError(
            "Dataset end must be after its start"
        )


def feature_from_row(row: dict) -> FeatureRecord:

    if row["schema_version"] != SCHEMA_VERSION:
        raise DatasetReadError(
            "Unsupported feature schema version: "
            f"{row['schema_version']}"
        )

    window_end = normalize_utc(
        row["window_end"]
    )

    if window_end.second != 0 or window_end.microsecond != 0:
        raise DatasetReadError(
            "Feature window is not minute-aligned"
        )

    if row["quality"] not in {
        "valid",
        "partial",
        "missing",
    }:
        raise DatasetReadError(
            f"Invalid quality: {row['quality']}"
        )

    if not isinstance(row["counts"], dict):
        raise DatasetReadError(
            "Feature counts must be an object"
        )

    return FeatureRecord(
        target_id=row["target_id"],
        window_end=window_end,
        metrics={
            name: row[name]
            for name in METRIC_COLUMNS
        },
        counts=dict(row["counts"]),
        quality=row["quality"],
        schema_version=row["schema_version"],
        ingested_at=normalize_utc(
            row["ingested_at"]
        ),
    )


def run_from_row(row: dict) -> ExperimentRun:

    if row["start_utc"] is None:
        raise DatasetReadError(
            f"Run has no start timestamp: {row['run_id']}"
        )

    start_utc = normalize_utc(
        row["start_utc"]
    )

    end_utc = (
        normalize_utc(row["end_utc"])
        if row["end_utc"] is not None
        else None
    )

    if end_utc is not None and end_utc <= start_utc:
        raise DatasetReadError(
            f"Invalid run interval: {row['run_id']}"
        )

    if row["status"] == "done" and end_utc is None:
        raise DatasetReadError(
            f"Completed run has no end: {row['run_id']}"
        )

    if row["status"] == "running" and end_utc is not None:
        raise DatasetReadError(
            f"Running run has an end: {row['run_id']}"
        )

    symptoms = row["expected_symptoms"]

    if not isinstance(symptoms, list) or not all(
        isinstance(item, str)
        for item in symptoms
    ):
        raise DatasetReadError(
            "Invalid expected symptoms"
        )

    return ExperimentRun(
        run_id=str(row["run_id"]),
        target_id=row["target_id"],
        scenario=row["scenario"],
        start_utc=start_utc,
        end_utc=end_utc,
        expected_symptoms=symptoms,
        status=row["status"],
        config_hash=row["config_hash"],
    )


class DatasetReader:
    """Read features and experiment metadata atomically."""

    def __init__(
        self,
        connection: psycopg.Connection,
    ):

        self.connection = connection

    def read_snapshot(
        self,
        start_utc: datetime,
        end_utc: datetime,
        target_ids: Sequence[str],
    ) -> DatasetSnapshot:

        validate_bounds(start_utc, end_utc)

        targets = tuple(
            sorted(set(target_ids))
        )

        if not targets or not all(
            target.strip()
            for target in targets
        ):
            raise DatasetReadError(
                "At least one valid target is required"
            )

        if (
            self.connection.info.transaction_status
            != TransactionStatus.IDLE
        ):
            raise DatasetReadError(
                "Dataset reader requires an idle connection"
            )

        with self.connection.transaction():

            with self.connection.cursor(
                row_factory=dict_row
            ) as cursor:

                cursor.execute(
                    """
                    SET TRANSACTION ISOLATION LEVEL
                    REPEATABLE READ READ ONLY
                    """
                )

                cursor.execute(
                    "SET LOCAL TIME ZONE 'UTC'"
                )

                cursor.execute(
                    """
                    SELECT transaction_timestamp()
                    AS captured_at
                    """
                )

                captured_at = normalize_utc(
                    cursor.fetchone()["captured_at"]
                )

                # Reject unknown target identifiers.
                cursor.execute(
                    """
                    SELECT target_id
                    FROM public.targets
                    WHERE target_id = ANY(%s::text[])
                    """,
                    (list(targets),),
                )

                known_targets = {
                    row["target_id"]
                    for row in cursor.fetchall()
                }

                unknown_targets = (
                    set(targets) - known_targets
                )

                if unknown_targets:
                    raise DatasetReadError(
                        "Unknown targets: "
                        + ", ".join(
                            sorted(unknown_targets)
                        )
                    )

                # Window interval: (start_utc, end_utc].
                cursor.execute(
                    """
                    SELECT
                        target_id,
                        window_end,
                        cpu_pct,
                        ram_pct,
                        disk_pct,
                        "net_rx_Bps",
                        "net_tx_Bps",
                        net_err_ps,
                        uptime_s,
                        latency_ms,
                        err_pct,
                        availability,
                        counts,
                        quality,
                        schema_version,
                        ingested_at
                    FROM public.features
                    WHERE target_id = ANY(%s::text[])
                      AND window_end > %s
                      AND window_end <= %s
                    ORDER BY window_end, target_id
                    """,
                    (
                        list(targets),
                        start_utc,
                        end_utc,
                    ),
                )

                features = [
                    feature_from_row(row)
                    for row in cursor.fetchall()
                ]

                # Keep unfinished and aborted runs because
                # their overlap may make labels ambiguous.
                cursor.execute(
                    """
                    SELECT
                        run_id,
                        target_id,
                        scenario,
                        start_utc,
                        end_utc,
                        expected_symptoms,
                        status,
                        config_hash
                    FROM public.experiment_runs
                    WHERE target_id = ANY(%s::text[])
                      AND status <> 'planned'
                      AND (
                          start_utc < %s
                          OR start_utc IS NULL
                      )
                      AND (
                          end_utc > %s
                          OR end_utc IS NULL
                      )
                    ORDER BY start_utc, run_id
                    """,
                    (
                        list(targets),
                        end_utc,
                        start_utc,
                    ),
                )

                runs = [
                    run_from_row(row)
                    for row in cursor.fetchall()
                ]

        return DatasetSnapshot(
            captured_at=captured_at,
            start_utc=start_utc,
            end_utc=end_utc,
            target_ids=targets,
            features=features,
            runs=runs,
        )


def main() -> int:

    parser = argparse.ArgumentParser(
        description="Read and inspect ML dataset snapshots"
    )

    parser.add_argument(
        "--start",
        required=True,
        type=parse_utc,
        help="UTC start timestamp, exclusive for window_end",
    )

    parser.add_argument(
        "--end",
        required=True,
        type=parse_utc,
        help="UTC end timestamp, inclusive for window_end",
    )

    parser.add_argument(
        "--target",
        action="append",
        required=True,
        help="Target ID; repeat for multiple targets",
    )

    args = parser.parse_args()

    try:

        with psycopg.connect(
            autocommit=True,
            connect_timeout=5,
            options="-c timezone=UTC",
        ) as connection:

            reader = DatasetReader(connection)

            snapshot = reader.read_snapshot(
                start_utc=args.start,
                end_utc=args.end,
                target_ids=args.target,
            )

        assignments = label_windows(
            [
                feature.as_window()
                for feature in snapshot.features
            ],
            snapshot.runs,
        )

        summary = {
            "captured_at": snapshot.captured_at.isoformat(),
            "start_utc": snapshot.start_utc.isoformat(),
            "end_utc": snapshot.end_utc.isoformat(),
            "targets": snapshot.target_ids,
            "feature_count": len(snapshot.features),
            "run_count": len(snapshot.runs),

            "quality_counts": dict(
                Counter(
                    feature.quality
                    for feature in snapshot.features
                )
            ),

            "run_status_counts": dict(
                Counter(
                    run.status
                    for run in snapshot.runs
                )
            ),

            "assignment_status_counts": dict(
                Counter(
                    assignment.status
                    for assignment in assignments
                )
            ),

            "exclusion_reasons": dict(
                Counter(
                    assignment.reason
                    for assignment in assignments
                    if assignment.reason is not None
                )
            ),
        }

        print(
            json.dumps(summary, indent=2)
        )

        return 0

    except (psycopg.Error, ValueError) as exc:

        print(
            f"ERROR: {type(exc).__name__}: {exc}"
        )

        return 1


if __name__ == "__main__":
    raise SystemExit(main())
