"""Associate metric windows with validated experimental runs."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Mapping, Sequence

from data.datasets.run_importer import (
    ExperimentRun,
    UNKNOWN_CONFIG_HASH,
)


WINDOW_DURATION = timedelta(seconds=60)

ALLOWED_LABELS = {
    "normal",
    "anomaly",
}


@dataclass(frozen=True)
class RunApproval:
    """Ground-truth validation based on external evidence."""

    label: str
    evidence_ref: str
    config_hash_verified: bool = False

    def __post_init__(self):

        if self.label not in ALLOWED_LABELS:
            raise ValueError(
                f"Unsupported label: {self.label}"
            )

        if not self.evidence_ref.strip():
            raise ValueError(
                "Ground-truth evidence is required"
            )


@dataclass(frozen=True)
class FeatureWindow:
    target_id: str
    window_end: datetime
    quality: str


@dataclass(frozen=True)
class WindowAssignment:
    target_id: str
    window_end: datetime
    run_id: str | None
    label: str | None
    status: str
    reason: str | None
    evidence_ref: str | None = None


def validate_window(window: FeatureWindow) -> None:

    if window.window_end.utcoffset() != timedelta(0):
        raise ValueError(
            "Window timestamp must use UTC"
        )

    if (
        window.window_end.second != 0
        or window.window_end.microsecond != 0
    ):
        raise ValueError(
            "Window must be aligned to a UTC minute"
        )

    if not window.target_id.strip():
        raise ValueError(
            "Target ID is required"
        )

    if window.quality not in {
        "valid", "partial", "missing"
    }:
        raise ValueError(
            f"Unknown quality: {window.quality}"
        )


def overlaps_window(
    window: FeatureWindow,
    run: ExperimentRun,
) -> bool:
    """Check whether a run intersects a metric window."""

    if run.target_id != window.target_id:
        return False

    if run.status == "planned":
        return False

    window_start = (
        window.window_end - WINDOW_DURATION
    )

    return (
        run.start_utc < window.window_end
        and (
            run.end_utc is None
            or run.end_utc > window_start
        )
    )


def fully_covers_window(
    window: FeatureWindow,
    run: ExperimentRun,
) -> bool:
    """Require the complete 60-second window."""

    if run.target_id != window.target_id:
        return False

    if run.end_utc is None:
        return False

    window_start = (
        window.window_end - WINDOW_DURATION
    )

    return (
        window_start >= run.start_utc
        and window.window_end <= run.end_utc
    )


def label_window(
    window: FeatureWindow,
    runs: Sequence[ExperimentRun],
    approvals: Mapping[str, RunApproval] | None = None,
) -> WindowAssignment:

    validate_window(window)

    if approvals is None:
        approvals = {}

    def result(
        status: str,
        reason: str | None,
        run_id: str | None = None,
        label: str | None = None,
        evidence_ref: str | None = None,
    ) -> WindowAssignment:

        return WindowAssignment(
            target_id=window.target_id,
            window_end=window.window_end,
            run_id=run_id,
            label=label,
            status=status,
            reason=reason,
            evidence_ref=evidence_ref,
        )

    if window.quality != "valid":
        return result(
            "excluded",
            f"quality_{window.quality}",
        )

    matching_runs = [
        run
        for run in runs
        if overlaps_window(window, run)
    ]

    if not matching_runs:
        return result(
            "excluded",
            "outside_experiment",
        )

    if len(matching_runs) > 1:
        return result(
            "excluded",
            "overlapping_runs",
        )

    run = matching_runs[0]

    if run.status != "done":
        return result(
            "excluded",
            "run_not_completed",
            run_id=run.run_id,
        )

    if not fully_covers_window(window, run):
        return result(
            "excluded",
            "partial_run_coverage",
            run_id=run.run_id,
        )

    approval = approvals.get(run.run_id)

    if approval is None:
        return result(
            "unreviewed",
            "ground_truth_not_verified",
            run_id=run.run_id,
        )

    if (
        run.config_hash == UNKNOWN_CONFIG_HASH
        or not approval.config_hash_verified
    ):
        return result(
            "provisional",
            "configuration_not_verified",
            run_id=run.run_id,
            label=approval.label,
            evidence_ref=approval.evidence_ref,
        )

    return result(
        "eligible",
        None,
        run_id=run.run_id,
        label=approval.label,
        evidence_ref=approval.evidence_ref,
    )


def label_windows(
    windows: Sequence[FeatureWindow],
    runs: Sequence[ExperimentRun],
    approvals: Mapping[str, RunApproval] | None = None,
) -> list[WindowAssignment]:
    """Produce separate ground-truth assignments."""

    return [
        label_window(
            window,
            runs,
            approvals,
        )
        for window in windows
    ]
