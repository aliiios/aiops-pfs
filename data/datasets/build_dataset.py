
"""Build reproducible ML datasets from PostgreSQL and ground truth."""

import argparse
import json
import re

from collections import Counter
from pathlib import Path
from uuid import UUID

import psycopg

from data.datasets.dataset_reader import (
    DatasetReader,
    DatasetSnapshot,
)

from data.datasets.run_importer import (
    parse_utc,
    UNKNOWN_CONFIG_HASH,
)

from data.datasets.window_labeler import (
    PhaseApproval,
    RunApproval,
    label_windows,
)

from data.datasets.dataset_splitter import (
    PARTITIONS,
    SplitConfig,
    SplitResult,
    split_dataset,
)

from data.datasets.dataset_exporter import (
    export_dataset,
)


class DatasetBuildError(ValueError):
    """Invalid dataset build configuration."""


def load_phases(
    record: dict,
    run,
    version: int,
) -> tuple[PhaseApproval, ...]:
    """Validate optional phase metadata against its completed run."""

    if "phases" not in record:
        return ()

    if version != 2:
        raise DatasetBuildError(
            "Phases require approvals version 2"
        )

    raw_phases = record["phases"]

    if (
        not isinstance(raw_phases, list)
        or not raw_phases
    ):
        raise DatasetBuildError(
            "Phases must be a non-empty list"
        )

    if record.get("label") is not None:
        raise DatasetBuildError(
            "Phased runs must not have a whole-run label"
        )

    phases = []

    for item in raw_phases:

        if not isinstance(item, dict) or set(item) != {
            "phase",
            "start_utc",
            "end_utc",
        }:
            raise DatasetBuildError(
                "Invalid phase record"
            )

        if not isinstance(
            item["phase"],
            str,
        ):
            raise DatasetBuildError(
                "Invalid phase name"
            )

        try:

            phase = PhaseApproval(
                phase=item["phase"],
                start_utc=parse_utc(
                    item["start_utc"],
                    "phase.start_utc",
                ),
                end_utc=parse_utc(
                    item["end_utc"],
                    "phase.end_utc",
                ),
            )

        except (
            ValueError,
            TypeError,
        ) as exc:

            raise DatasetBuildError(
                f"Invalid phase for "
                f"{run.run_id}: {exc}"
            ) from exc

        if (
            run.end_utc is None
            or phase.start_utc < run.start_utc
            or phase.end_utc > run.end_utc
        ):
            raise DatasetBuildError(
                "Phase outside run boundaries: "
                f"{run.run_id}"
            )

        if (
            phases
            and phase.start_utc
            < phases[-1].end_utc
        ):
            raise DatasetBuildError(
                "Phases must be ordered "
                "and non-overlapping"
            )

        phases.append(phase)

    return tuple(phases)


def load_approvals(
    path: Path,
    snapshot: DatasetSnapshot,
) -> dict[str, RunApproval]:
    """Load explicit ground-truth approvals for selected runs."""

    try:

        document = json.loads(
            Path(path).read_text(
                encoding="utf-8"
            )
        )

    except (
        OSError,
        UnicodeError,
        json.JSONDecodeError,
    ) as exc:

        raise DatasetBuildError(
            f"Cannot read approvals: {exc}"
        ) from exc

    if not isinstance(document, dict):
        raise DatasetBuildError(
            "Approvals must be a JSON object"
        )

    if (
        type(document.get("version")) is not int
        or document["version"] not in (1, 2)
    ):
        raise DatasetBuildError(
            "Unsupported approvals version"
        )

    version = document["version"]

    records = document.get("runs")

    if not isinstance(records, list):
        raise DatasetBuildError(
            "Approvals must contain a runs list"
        )

    runs_by_id = {
        run.run_id: run
        for run in snapshot.runs
    }

    approvals = {}

    for record in records:

        if not isinstance(record, dict):
            raise DatasetBuildError(
                "Invalid approval record"
            )

        try:

            run_id = str(
                UUID(record["run_id"])
            )

        except (
            KeyError,
            ValueError,
            TypeError,
            AttributeError,
        ) as exc:

            raise DatasetBuildError(
                "Invalid approval run ID"
            ) from exc

        if run_id in approvals:
            raise DatasetBuildError(
                f"Duplicate approval: {run_id}"
            )

        run = runs_by_id.get(run_id)

        if run is None:
            raise DatasetBuildError(
                "Approval references an unknown "
                f"or unselected run: {run_id}"
            )

        if (
            run.status != "done"
            or run.end_utc is None
        ):
            raise DatasetBuildError(
                f"Cannot approve unfinished run: "
                f"{run_id}"
            )

        label = record.get("label")

        evidence_ref = record.get(
            "evidence_ref"
        )

        verified = record.get(
            "config_hash_verified",
            False,
        )

        config_hash = record.get(
            "config_hash"
        )

        # Load and validate experimental phases.
        phases = load_phases(
            record,
            run,
            version,
        )

        # Traditional runs must have one label.
        if not phases and (
            not isinstance(label, str)
            or label not in {
                "normal",
                "anomaly",
            }
        ):
            raise DatasetBuildError(
                f"Invalid label: {run_id}"
            )

        if (
            not isinstance(evidence_ref, str)
            or not evidence_ref.strip()
        ):
            raise DatasetBuildError(
                f"Missing evidence: {run_id}"
            )

        if type(verified) is not bool:
            raise DatasetBuildError(
                "config_hash_verified must be boolean"
            )

        if config_hash is not None:

            if (
                not isinstance(config_hash, str)
                or not re.fullmatch(
                    r"[0-9a-f]{64}",
                    config_hash,
                )
            ):
                raise DatasetBuildError(
                    f"Invalid configuration hash: "
                    f"{run_id}"
                )

            if config_hash != run.config_hash:
                raise DatasetBuildError(
                    f"Configuration hash mismatch: "
                    f"{run_id}"
                )

        if verified:

            if (
                run.config_hash
                == UNKNOWN_CONFIG_HASH
                or config_hash is None
            ):
                raise DatasetBuildError(
                    "Verified configuration evidence "
                    f"is missing: {run_id}"
                )

        try:

            approvals[run_id] = RunApproval(
                label=label,
                evidence_ref=evidence_ref,
                config_hash_verified=verified,
                phases=phases,
            )

        except ValueError as exc:

            raise DatasetBuildError(
                f"Invalid approval for "
                f"{run_id}: {exc}"
            ) from exc

    return approvals


def prepare_dataset(
    snapshot: DatasetSnapshot,
    approvals: dict[str, RunApproval],
    config: SplitConfig,
) -> SplitResult:
    """Label and split a consistent dataset snapshot."""

    windows = [
        feature.as_window()
        for feature in snapshot.features
    ]

    assignments = label_windows(
        windows,
        snapshot.runs,
        approvals,
    )

    return split_dataset(
        snapshot,
        assignments,
        config,
    )


def summarize(
    snapshot: DatasetSnapshot,
    result: SplitResult,
    approval_count: int,
) -> dict:
    """Create a diagnostic summary for dry-run or publication."""

    partition_summary = {}

    for partition in PARTITIONS:

        rows = result.partitions[
            partition
        ]

        partition_summary[partition] = {
            "row_count": len(rows),

            "run_count": len({
                row.assignment.run_id
                for row in rows
            }),

            "label_counts": dict(
                Counter(
                    row.assignment.label
                    for row in rows
                )
            ),

            "phase_counts": dict(
                sorted(
                    Counter(
                        row.assignment.phase
                        or "unphased"
                        for row in rows
                    ).items()
                )
            ),
        }

    empty_partitions = [
        partition
        for partition in PARTITIONS
        if not result.partitions[partition]
    ]

    excluded_phase_counts = Counter(
        item.assignment.phase or "unphased"
        for item in result.excluded_rows
    )

    return {
        "captured_at": (
            snapshot.captured_at.isoformat()
        ),

        "start_utc": (
            snapshot.start_utc.isoformat()
        ),

        "end_utc": (
            snapshot.end_utc.isoformat()
        ),

        "target_ids": snapshot.target_ids,

        "source_feature_count": len(
            snapshot.features
        ),

        "source_run_count": len(
            snapshot.runs
        ),

        "approved_run_count": approval_count,

        "embargo_s": int(
            result.config.embargo.total_seconds()
        ),

        "partitions": partition_summary,

        "total_rows": result.total_rows,

        "exclusion_counts": (
            result.exclusion_counts
        ),

        "excluded_row_count": len(
            result.excluded_rows
        ),

        "excluded_phase_counts": dict(
            sorted(
                excluded_phase_counts.items()
            )
        ),

        "empty_partitions": empty_partitions,

        "ready_for_export": (
            not empty_partitions
        ),
    }


def create_parser() -> argparse.ArgumentParser:

    parser = argparse.ArgumentParser(
        description=(
            "Build versioned chronological "
            "ML datasets"
        )
    )

    parser.add_argument(
        "--start",
        required=True,
        type=parse_utc,
    )

    parser.add_argument(
        "--end",
        required=True,
        type=parse_utc,
    )

    parser.add_argument(
        "--target",
        action="append",
        required=True,
    )

    parser.add_argument(
        "--train-end",
        required=True,
        type=parse_utc,
    )

    parser.add_argument(
        "--validation-end",
        required=True,
        type=parse_utc,
    )

    parser.add_argument(
        "--history-s",
        type=int,
        required=True,
    )

    parser.add_argument(
        "--forecast-horizon-s",
        type=int,
        default=300,
    )

    parser.add_argument(
        "--approvals",
        type=Path,
    )

    parser.add_argument(
        "--output-root",
        type=Path,
    )

    parser.add_argument(
        "--version",
    )

    parser.add_argument(
        "--source-revision",
    )

    parser.add_argument(
        "--publish",
        action="store_true",
        help=(
            "Publish the dataset. "
            "Default mode is dry-run."
        ),
    )

    return parser


def main(argv=None) -> int:

    parser = create_parser()

    args = parser.parse_args(argv)

    if args.publish:

        if not all((
            args.approvals,
            args.output_root,
            args.version,
            args.source_revision,
        )):
            parser.error(
                "--publish requires --approvals, "
                "--output-root, --version "
                "and --source-revision"
            )

    try:

        config = SplitConfig(
            train_end=args.train_end,
            validation_end=args.validation_end,
            history_s=args.history_s,
            forecast_horizon_s=(
                args.forecast_horizon_s
            ),
        )

        with psycopg.connect(
            autocommit=True,
            connect_timeout=5,
            options="-c timezone=UTC",
        ) as connection:

            reader = DatasetReader(
                connection
            )

            snapshot = reader.read_snapshot(
                start_utc=args.start,
                end_utc=args.end,
                target_ids=args.target,
            )

        approvals = (
            load_approvals(
                args.approvals,
                snapshot,
            )
            if args.approvals is not None
            else {}
        )

        result = prepare_dataset(
            snapshot,
            approvals,
            config,
        )

        summary = summarize(
            snapshot,
            result,
            len(approvals),
        )

        print(json.dumps(
            {
                "mode": (
                    "publish"
                    if args.publish
                    else "dry-run"
                ),
                **summary,
            },
            indent=2,
        ))

        if not args.publish:

            print(
                "PASS: Dataset dry-run completed"
            )

            return 0

        if not summary["ready_for_export"]:
            raise DatasetBuildError(
                "Cannot publish with empty partitions"
            )

        destination = export_dataset(
            snapshot=snapshot,
            result=result,
            output_root=args.output_root,
            version=args.version,
            source_revision=args.source_revision,
        )

        print(json.dumps(
            {
                "event": "dataset_published",
                "path": str(destination),
                "version": args.version,
                "total_rows": result.total_rows,
            },
            indent=2,
        ))

        return 0

    except (
        psycopg.Error,
        ValueError,
        OSError,
    ) as exc:

        print(
            f"ERROR: {type(exc).__name__}: {exc}"
        )

        return 1


if __name__ == "__main__":
    raise SystemExit(main())
