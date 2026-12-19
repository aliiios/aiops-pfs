from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite
from numbers import Real

from ml.src.input_validation import validate_feature_window
from ml.src.results import build_anomaly_result
from ml.src.robust_baseline import MADBaseline


@dataclass(frozen=True)
class MADModelSpec:
    """A fitted model and its versioned decision threshold."""

    model_version: str
    threshold: float
    baseline: MADBaseline | None

    def __post_init__(self):
        if not isinstance(self.model_version, str):
            raise TypeError("Model version must be a string")

        if not self.model_version.strip():
            raise ValueError("Model version must not be empty")

        if isinstance(self.threshold, bool) or not isinstance(self.threshold, Real):
            raise TypeError("Threshold must be numeric")

        if not isfinite(self.threshold) or self.threshold <= 0:
            raise ValueError("MAD threshold must be positive and finite")


def infer_mad(
    row: Mapping[str, object],
    models: Mapping[tuple[str, str], MADModelSpec],
) -> list[dict]:
    """Score a feature window using registered MAD models."""
    window = validate_feature_window(row)

    applicable = {"cpu_pct"}

    if window.profile == "host":
        applicable.add("disk_pct")

    results = []

    for (target_id, metric), spec in sorted(models.items()):
        if target_id != window.target_id:
            continue

        if metric not in applicable:
            raise ValueError(f"Unsupported MAD metric for target: {metric}")

        score = None
        quality = window.quality

        if quality == "valid":
            if spec.baseline is not None:
                score = spec.baseline.score(window.metrics[metric])

            if score is None:
                quality = "partial"

        result = build_anomaly_result(
            window,
            metric=metric,
            method="mad",
            unit="dimensionless",
            model_version=spec.model_version,
            score=score,
            threshold=spec.threshold,
            quality=quality,
        )

        results.append(result)

    return results
