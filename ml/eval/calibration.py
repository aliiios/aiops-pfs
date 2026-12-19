from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite

from ml.eval.metrics import BinaryMetrics, evaluate_binary


@dataclass(frozen=True)
class CalibrationResult:
    threshold: float
    metrics: BinaryMetrics


def select_mad_threshold(
    labels: Sequence[int],
    scores: Sequence[float | None],
    candidates: Sequence[float],
) -> CalibrationResult:
    """Select a threshold using labelled validation observations."""
    if len(labels) != len(scores):
        raise ValueError("Labels and scores must have equal lengths")

    if any(label not in (0, 1) for label in labels):
        raise ValueError("Invalid labels")

    if any(
        score is not None and (not isfinite(score) or score < 0) for score in scores
    ):
        raise ValueError("Scores must be finite and non-negative")

    if not candidates or any(not isfinite(value) or value <= 0 for value in candidates):
        raise ValueError("Invalid candidate thresholds")

    valid_labels = {
        label for label, score in zip(labels, scores, strict=True) if score is not None
    }

    if valid_labels != {0, 1}:
        raise ValueError("Validation requires both healthy and anomalous data")

    results = []

    for threshold in candidates:
        predictions = [
            None if score is None else bool(score >= threshold) for score in scores
        ]

        metrics = evaluate_binary(labels, predictions)

        results.append(
            CalibrationResult(
                threshold=float(threshold),
                metrics=metrics,
            )
        )

    return max(
        results,
        key=lambda result: (
            result.metrics.f1 or 0.0,
            -result.metrics.fp,
            result.threshold,
        ),
    )
