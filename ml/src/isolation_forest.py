from collections.abc import Iterable
from dataclasses import dataclass
from math import isfinite
from numbers import Real

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler


def _numeric_row(row):
    """Return finite numeric features, or None for invalid data."""
    result = []

    for value in row:
        if isinstance(value, (bool, np.bool_)):
            return None

        if not isinstance(value, Real):
            return None

        try:
            number = float(value)
        except (OverflowError, ValueError):
            return None

        if not isfinite(number):
            return None

        result.append(number)

    return result


@dataclass(frozen=True)
class IsolationForestModel:
    feature_names: tuple[str, ...]
    pipeline: Pipeline

    def score_windows(
        self,
        features: pd.DataFrame,
        *,
        quality_ok: Iterable[bool],
    ) -> list[float | None]:
        """Return anomaly scores, preserving unknown observations."""
        if tuple(features.columns) != self.feature_names:
            raise ValueError("Invalid feature order or feature names")

        quality = list(quality_ok)

        if len(quality) != len(features):
            raise ValueError("Quality length does not match data")

        scores = [None] * len(features)
        valid_rows = []
        valid_positions = []

        for position, (row, valid) in enumerate(
            zip(
                features.itertuples(index=False, name=None),
                quality,
                strict=True,
            )
        ):
            if not isinstance(valid, (bool, np.bool_)) or not valid:
                continue

            values = _numeric_row(row)

            if values is None:
                continue

            valid_rows.append(values)
            valid_positions.append(position)

        if valid_rows:
            predictions = -self.pipeline.decision_function(
                np.asarray(valid_rows, dtype=float)
            )

            for position, score in zip(valid_positions, predictions, strict=True):
                scores[position] = float(score)

        return scores


def fit_isolation_forest(
    healthy_features: pd.DataFrame,
    *,
    random_seed: int = 42,
) -> IsolationForestModel:
    """Fit preprocessing and Isolation Forest on healthy data."""
    names = tuple(healthy_features.columns)

    if not names or len(set(names)) != len(names):
        raise ValueError("Invalid feature names")

    if len(healthy_features) < 5:
        raise ValueError("At least five healthy windows are required")

    rows = []

    for row in healthy_features.itertuples(index=False, name=None):
        values = _numeric_row(row)

        if values is None:
            raise ValueError("Invalid healthy training data")

        rows.append(values)

    pipeline = Pipeline(
        [
            ("scaler", StandardScaler()),
            (
                "forest",
                IsolationForest(
                    n_estimators=100,
                    contamination="auto",
                    random_state=random_seed,
                    n_jobs=1,
                ),
            ),
        ]
    )

    pipeline.fit(np.asarray(rows, dtype=float))

    return IsolationForestModel(
        feature_names=names,
        pipeline=pipeline,
    )
