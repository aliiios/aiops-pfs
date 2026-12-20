from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite
from numbers import Real

import pandas as pd

from ml.src.feature_extraction import (
    extract_feature_vector,
    feature_names_for_profile,
)
from ml.src.input_validation import validate_feature_window
from ml.src.isolation_forest import IsolationForestModel
from ml.src.results import build_anomaly_result


@dataclass(frozen=True)
class IFModelSpec:
    """A versioned Isolation Forest model for a target profile."""

    model_version: str
    threshold: float
    model: IsolationForestModel | None

    def __post_init__(self):
        if not isinstance(self.model_version, str):
            raise TypeError("Model version must be a string")

        if not self.model_version.strip():
            raise ValueError("Model version must not be empty")

        if isinstance(self.threshold, bool) or not isinstance(self.threshold, Real):
            raise TypeError("Threshold must be numeric")

        if not isfinite(self.threshold):
            raise ValueError("Threshold must be finite")


def infer_isolation_forest(
    row: Mapping[str, object],
    models: Mapping[str, IFModelSpec],
) -> list[dict]:
    """Score a window using its registered profile model."""
    window = validate_feature_window(row)

    spec = models.get(window.profile)

    if spec is None:
        return []

    expected_names = feature_names_for_profile(window.profile)

    if spec.model is not None and spec.model.feature_names != expected_names:
        raise ValueError("Model features do not match target profile")

    score = None
    quality = window.quality

    if quality == "valid":
        vector = extract_feature_vector(window)

        if vector is not None and spec.model is not None:
            features = pd.DataFrame(
                [vector.values],
                columns=list(vector.names),
            )

            scores = spec.model.score_windows(
                features,
                quality_ok=[True],
            )

            score = scores[0]

        if score is None or not isfinite(score):
            score = None
            quality = "partial"

    result = build_anomaly_result(
        window,
        metric="multivariate",
        method="isolation_forest",
        unit="dimensionless",
        model_version=spec.model_version,
        score=score,
        threshold=spec.threshold,
        quality=quality,
    )

    return [result]
