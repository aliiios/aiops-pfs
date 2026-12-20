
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

PHASE_LABELS = {
    "baseline": "normal",
    "fault": "anomaly",
    "recovery": None,
}


@dataclass(frozen=True)
class PhaseApproval:
    """Externally verified experimental phase."""

    phase: str
    start_utc: datetime
    end_utc: datetime

    def __post_init__(self):
        if self.phase not in PHASE_LABELS:
            raise ValueError(
                f"Unsupported phase: {self.phase}"
            )

        if (
            self.start_utc.utcoffset() != timedelta(0)
            or self.end_utc.utcoffset() != timedelta(0)
        ):
            raise ValueError(
                "Phase timestamps must use UTC"
            )

        if self.end_utc <= self.start_utc:
            raise ValueError(
                "Phase end must be after start"
            )

    @property
    def label(self) -> str | None:
        return PHASE_LABELS[self.phase]


@dataclass(frozen=True)
class RunApproval:
    """Ground-truth validation based on external evidence."""

    label: str | None
    evidence_ref: str
    config_hash_verified: bool = False
    phases: tuple[PhaseApproval, ...] = ()

    def __post_init__(self):

        if not self.evidence_ref.strip():
            raise ValueError(
                "Ground-truth evidence is required"
            )

        phases = tuple(self.phases)

        object.__setattr__(
            self,
            "phases",
            phases,
        )

        if phases:
            if self.label is not None:
                raise ValueError(
                    "Phased runs must not have a whole-run label"
                )

            for previous, current in zip(
                phases,
                phases[1:],
            ):
                if current.start_utc < previous.end_utc:
                    raise ValueError(
                        "Phases must be ordered and non-overlapping"
                    )

        elif self.label not in ALLOWED_LABELS:
            raise ValueError(
                f"Unsupported label: {self.label}"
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
    phase: str | None = None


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
        phase: str | None = None,
    ) -> WindowAssignment:

        return WindowAssignment(
            target_id=window.target_id,
            window_end=window.window_end,
            run_id=run_id,
            label=label,
            status=status,
            reason=reason,
            evidence_ref=evidence_ref,
            phase=phase,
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

    label = approval.label
    phase = None

    # Phase-aware labeling.
    if approval.phases:

        # All declared phases must belong to the run.
        for item in approval.phases:
            if (
                item.start_utc < run.start_utc
                or item.end_utc > run.end_utc
            ):
                raise ValueError(
                    f"Phase outside run boundaries: {run.run_id}"
                )

        window_start = (
            window.window_end - WINDOW_DURATION
        )

        covering_phases = [
            item
            for item in approval.phases
            if item.start_utc <= window_start
            and window.window_end <= item.end_utc
        ]

        # Windows crossing phase boundaries or gaps
        # must not receive a binary ML label.
        if not covering_phases:
            return result(
                "excluded",
                "phase_transition",
                run_id=run.run_id,
                evidence_ref=approval.evidence_ref,
                phase="transition",
            )

        selected = covering_phases[0]

        phase = selected.phase
        label = selected.label

        # Recovery is recorded but excluded from ML.
        if phase == "recovery":
            return result(
                "excluded",
                "recovery_phase",
                run_id=run.run_id,
                evidence_ref=approval.evidence_ref,
                phase=phase,
            )

    # A known and verified configuration is mandatory.
    if (
        run.config_hash == UNKNOWN_CONFIG_HASH
        or not approval.config_hash_verified
    ):
        return result(
            "provisional",
            "configuration_not_verified",
            run_id=run.run_id,
            label=label,
            evidence_ref=approval.evidence_ref,
            phase=phase,
        )

    return result(
        "eligible",
        None,
        run_id=run.run_id,
        label=label,
        evidence_ref=approval.evidence_ref,
        phase=phase,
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
