from collections.abc import Sequence
from math import isfinite

import pandas as pd

from ml.eval.calibration import CalibrationResult
from ml.eval.metrics import evaluate_binary
from ml.eval.synthetic_fixture import build_synthetic_fixture
from ml.src.isolation_forest import IsolationForestModel
from ml.train.train_isolation_forest import fit_fixture_model


def predict_from_scores(
    scores: Sequence[float | None],
    threshold: float,
) -> list[bool | None]:
    """Convert anomaly scores into explicit decisions."""
    if not isfinite(threshold):
        raise ValueError("Threshold must be finite")

    predictions = []

    for score in scores:
        if score is None:
            predictions.append(None)
        elif not isfinite(score):
            raise ValueError("Signature contains an invalid score")
        else:
            predictions.append(bool(score >= threshold))

    return predictions


def select_if_threshold(
    labels: Sequence[int],
    scores: Sequence[float | None],
) -> CalibrationResult:
    """Select an Isolation Forest threshold on validation data."""
    if len(labels) != len(scores):
        raise ValueError("Labels and scores must have equal lengths")

    if any(label not in (0, 1) for label in labels):
        raise ValueError("Invalid labels")

    pairs = []

    for label, score in zip(labels, scores, strict=True):
        if score is not None:
            if not isfinite(score):
                raise ValueError("Scores must be finite")

            pairs.append((label, score))

    if {label for label, _ in pairs} != {0, 1}:
        raise ValueError("Validation requires healthy and anomalous windows")

    candidates = sorted({float(score) for _, score in pairs})

    results = []

    for threshold in candidates:
        predictions = predict_from_scores(
            scores,
            threshold,
        )

        metrics = evaluate_binary(
            labels,
            predictions,
        )

        results.append(
            CalibrationResult(
                threshold=threshold,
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


def calibrate_fixture(
    data: pd.DataFrame,
    model: IsolationForestModel,
) -> CalibrationResult:
    """Calibrate using the validation partition only."""
    validation = data[data["partition"] == "validation"]

    if validation.empty:
        raise ValueError("Validation dataset is empty")

    label_columns = validation[["cpu_label", "disk_label"]]

    if not label_columns.isin([0, 1]).all().all():
        raise ValueError("Invalid validation labels")

    labels = (
        ((validation["cpu_label"] == 1) | (validation["disk_label"] == 1))
        .astype(int)
        .tolist()
    )

    features = validation.loc[:, list(model.feature_names)]

    scores = model.score_windows(
        features,
        quality_ok=validation["quality_ok"].tolist(),
    )

    return select_if_threshold(labels, scores)


def main():
    data = build_synthetic_fixture(seed=42)

    model = fit_fixture_model(data)

    result = calibrate_fixture(data, model)

    metrics = result.metrics

    print("SYNTHETIC VALIDATION CALIBRATION")
    print(f"Threshold: {result.threshold:.10f}")
    print("TP:", metrics.tp)
    print("TN:", metrics.tn)
    print("FP:", metrics.fp)
    print("FN:", metrics.fn)
    print("Unknown:", metrics.unknown)
    print("Precision:", metrics.precision)
    print("Recall:", metrics.recall)
    print("F1:", metrics.f1)
    print("Coverage:", metrics.coverage)
    print("Test partition not evaluated.")


if __name__ == "__main__":
    main()
