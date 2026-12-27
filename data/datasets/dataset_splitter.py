
"""Chronological, run-level dataset splitting without data leakage."""

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Sequence

from data.datasets.dataset_reader import (
    DatasetSnapshot,
    FeatureRecord,
    validate_bounds,
)

from data.datasets.run_importer import (
    ExperimentRun,
    UNKNOWN_CONFIG_HASH,
)

from data.datasets.window_labeler import (
    ALLOWED_LABELS,
    PHASE_LABELS,
    WindowAssignment,
    fully_covers_window,
)


PARTITIONS = (
    "train",
    "validation",
    "test",
)

POLICY_EXCLUDED_RUNS = {
    "88cf4ab0-130c-464b-80b0-e3dc54e69e1e": "policy_excluded_cf6c",
}


class DatasetSplitError(ValueError):
    """Invalid dataset split or inconsistent ground truth."""


@dataclass(frozen=True)
class SplitConfig:
    """Explicit temporal boundaries and leakage protection."""

    train_end: datetime
    validation_end: datetime
    history_s: int
    forecast_horizon_s: int = 300

    def __post_init__(self):

        validate_bounds(
            self.train_end,
            self.validation_end,
        )

        if (
            type(self.history_s) is not int
            or self.history_s < 60
        ):
            raise DatasetSplitError(
                "History must be at least 60 seconds"
            )

        if (
            type(self.forecast_horizon_s) is not int
            or self.forecast_horizon_s < 0
        ):
            raise DatasetSplitError(
                "Invalid forecast horizon"
            )

        if (
            self.train_end + self.embargo
            >= self.validation_end
        ):
            raise DatasetSplitError(
                "Validation period is too short "
                "for the configured embargo"
            )

    @property
    def embargo(self) -> timedelta:

        return timedelta(
            seconds=(
                self.history_s
                + self.forecast_horizon_s
            )
        )


@dataclass(frozen=True)
class SplitRow:
    """Feature and ground truth kept as separate objects."""

    feature: FeatureRecord
    assignment: WindowAssignment


@dataclass(frozen=True)
class SplitExclusion:
    """An excluded window and its actual exclusion reason."""

    assignment: WindowAssignment
    reason: str


@dataclass(frozen=True)
class SplitResult:

    partitions: dict[str, list[SplitRow]]
    run_partitions: dict[str, str]
    exclusion_counts: dict[str, int]
    config: SplitConfig

    excluded_rows: list[SplitExclusion] = field(
        default_factory=list
    )

    @property
    def total_rows(self) -> int:

        return sum(
            len(rows)
            for rows in self.partitions.values()
        )


def assign_run_partition(
    run: ExperimentRun,
    config: SplitConfig,
) -> str | None:
    """Assign a complete run to exactly one chronological split."""

    if run.status != "done":
        return None

    if run.end_utc is None:
        return None

    if run.end_utc <= run.start_utc:
        raise DatasetSplitError(
            f"Invalid run interval: {run.run_id}"
        )

    # Entire run must belong to the training period.
    if run.end_utc <= config.train_end:
        return "train"

    # Validation starts after the first embargo.
    validation_start = (
        config.train_end + config.embargo
    )

    if (
        run.start_utc >= validation_start
        and run.end_utc <= config.validation_end
    ):
        return "validation"

    # Test starts after the second embargo.
    test_start = (
        config.validation_end + config.embargo
    )

    if run.start_utc >= test_start:
        return "test"

    # Never divide a run across partitions.
    return None


def feature_key(
    feature: FeatureRecord,
) -> tuple[str, datetime]:

    return (
        feature.target_id,
        feature.window_end,
    )


def assignment_key(
    assignment: WindowAssignment,
) -> tuple[str, datetime]:

    return (
        assignment.target_id,
        assignment.window_end,
    )


def split_dataset(
    snapshot: DatasetSnapshot,
    assignments: Sequence[WindowAssignment],
    config: SplitConfig,
) -> SplitResult:
    """Split eligible feature windows by complete experimental runs."""

    if not (
        snapshot.start_utc
        < config.train_end
        < config.validation_end
        < snapshot.end_utc
    ):
        raise DatasetSplitError(
            "Split boundaries must be inside "
            "the dataset snapshot"
        )

    if (
        config.validation_end + config.embargo
        >= snapshot.end_utc
    ):
        raise DatasetSplitError(
            "Snapshot has no test period "
            "after the embargo"
        )

    runs_by_id = {}

    for run in snapshot.runs:

        if run.run_id in runs_by_id:
            raise DatasetSplitError(
                f"Duplicate run ID: {run.run_id}"
            )

        runs_by_id[run.run_id] = run

    assignments_by_key = {}

    for assignment in assignments:

        key = assignment_key(assignment)

        if key in assignments_by_key:
            raise DatasetSplitError(
                f"Duplicate assignment: {key}"
            )

        assignments_by_key[key] = assignment

    features_by_key = {}

    for feature in snapshot.features:

        key = feature_key(feature)

        if key in features_by_key:
            raise DatasetSplitError(
                f"Duplicate feature: {key}"
            )

        features_by_key[key] = feature

    # Every feature must have exactly one assignment.
    if (
        set(features_by_key)
        != set(assignments_by_key)
    ):
        raise DatasetSplitError(
            "Feature and assignment keys do not match"
        )

    partitions = {
        partition: []
        for partition in PARTITIONS
    }

    run_partitions = {}
    run_labels = {}
    exclusions = Counter()
    excluded_rows = []

    # Detect phased runs before processing any row.
    # Even if a snapshot contains only the baseline
    # of a phased run, it must not enter training.
    phased_run_ids = {
        assignment.run_id
        for assignment in assignments
        if assignment.run_id is not None
        and assignment.phase is not None
    }

    def exclude(
        assignment: WindowAssignment,
        reason: str,
    ) -> None:

        exclusions[reason] += 1

        excluded_rows.append(
            SplitExclusion(
                assignment=assignment,
                reason=reason,
            )
        )

    ordered_features = sorted(
        snapshot.features,
        key=lambda feature: (
            feature.window_end,
            feature.target_id,
        ),
    )

    for feature in ordered_features:

        assignment = assignments_by_key[
            feature_key(feature)
        ]

        # CF6C is the M1-identified validation run and is never eligible
        # for any ML partition, regardless of its approval record.
        if assignment.run_id in POLICY_EXCLUDED_RUNS:
            exclude(
                assignment,
                POLICY_EXCLUDED_RUNS[assignment.run_id],
            )
            continue

        # Exclude provisional, unverified,
        # recovery and transition windows.
        if assignment.status != "eligible":

            exclude(
                assignment,
                assignment.reason
                or assignment.status,
            )

            continue

        if feature.quality != "valid":
            raise DatasetSplitError(
                "Eligible assignment has invalid "
                "feature quality"
            )

        if assignment.label not in ALLOWED_LABELS:
            raise DatasetSplitError(
                "Eligible assignment has invalid label"
            )

        if not assignment.evidence_ref:
            raise DatasetSplitError(
                "Eligible assignment has no evidence"
            )

        run = runs_by_id.get(
            assignment.run_id
        )

        if run is None:
            raise DatasetSplitError(
                "Assignment references an unknown run"
            )

        if run.config_hash == UNKNOWN_CONFIG_HASH:
            raise DatasetSplitError(
                "Eligible run has unknown configuration"
            )

        if run.status != "done":
            raise DatasetSplitError(
                "Eligible assignment references "
                "an unfinished run"
            )

        if not fully_covers_window(
            feature.as_window(),
            run,
        ):
            raise DatasetSplitError(
                "Eligible window is not fully "
                "covered by its run"
            )

        # Phased runs may contain different labels.
        # However, each eligible label must match
        # its experimentally verified phase.
        if run.run_id in phased_run_ids:

            if (
                assignment.phase not in (
                    "baseline",
                    "fault",
                )
                or PHASE_LABELS[assignment.phase]
                != assignment.label
            ):
                raise DatasetSplitError(
                    "Invalid phase or label for run: "
                    f"{run.run_id}"
                )

        else:

            # Preserve the single-label invariant
            # for traditional whole-run approvals.
            previous_label = run_labels.get(
                run.run_id
            )

            if (
                previous_label is not None
                and previous_label != assignment.label
            ):
                raise DatasetSplitError(
                    "Inconsistent labels for run: "
                    f"{run.run_id}"
                )

            run_labels[run.run_id] = assignment.label

        partition = assign_run_partition(
            run,
            config,
        )

        if partition is None:

            exclude(
                assignment,
                "run_crosses_boundary_or_embargo",
            )

            continue

        # Reserve complete phased runs for evaluation.
        # Their baseline must not enter training either.
        if (
            partition == "train"
            and run.run_id in phased_run_ids
        ):

            exclude(
                assignment,
                "phased_run_in_training_period",
            )

            continue

        # Model fitting uses confirmed healthy windows.
        if (
            partition == "train"
            and assignment.label != "normal"
        ):

            exclude(
                assignment,
                "anomaly_in_training_period",
            )

            continue

        previous_partition = run_partitions.get(
            run.run_id
        )

        if (
            previous_partition is not None
            and previous_partition != partition
        ):
            raise DatasetSplitError(
                f"Run leakage detected: {run.run_id}"
            )

        run_partitions[
            run.run_id
        ] = partition

        partitions[partition].append(
            SplitRow(
                feature=feature,
                assignment=assignment,
            )
        )

    return SplitResult(
        partitions=partitions,
        run_partitions=run_partitions,
        exclusion_counts=dict(
            sorted(exclusions.items())
        ),
        config=config,
        excluded_rows=excluded_rows,
    )
