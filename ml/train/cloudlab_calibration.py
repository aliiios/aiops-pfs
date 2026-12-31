from collections import defaultdict
from dataclasses import dataclass

import pandas as pd

from ml.eval.calibrate_isolation_forest import select_if_threshold
from ml.eval.calibration import CalibrationResult, select_mad_threshold
from ml.eval.compare_baselines import MAD_CANDIDATES
from ml.src.dataset_loader import DatasetExample
from ml.src.feature_extraction import extract_feature_vector
from ml.train.cloudlab_training import FittedCloudLabModels


@dataclass(frozen=True)
class CalibratedCloudLabModels:
    if_thresholds: dict[str, CalibrationResult]
    mad_thresholds: dict[str, CalibrationResult]
    unavailable_mad: dict[str, str]


def calibrate_cloudlab_models(
    fitted: FittedCloudLabModels,
    validation: tuple[DatasetExample, ...],
) -> CalibratedCloudLabModels:
    """Calibrate fitted models using validation observations only."""
    if not validation:
        raise ValueError("Empty validation partition")

    profiles = defaultdict(list)
    targets = defaultdict(list)

    for example in validation:
        if (
            example.label not in ("normal", "anomaly")
            or example.window.quality != "valid"
        ):
            raise ValueError("Invalid validation example")

        profiles[example.window.profile].append(example)
        targets[example.window.target_id].append(example)

    if set(profiles) != set(fitted.if_models):
        raise ValueError("Validation profiles must match fitted profiles")

    if_thresholds = {}

    for profile, model in fitted.if_models.items():
        examples = profiles[profile]

        labels = [int(example.label == "anomaly") for example in examples]

        if set(labels) != {0, 1}:
            raise ValueError(f"Missing validation classes: {profile}")

        vectors = [extract_feature_vector(example.window) for example in examples]

        if any(vector is None for vector in vectors):
            raise ValueError("Invalid validation feature vector")

        frame = pd.DataFrame(
            [vector.values for vector in vectors],
            columns=list(model.feature_names),
        )

        scores = model.score_windows(
            frame,
            quality_ok=[True] * len(frame),
        )

        if_thresholds[profile] = select_if_threshold(labels, scores)

    mad_thresholds = {}
    unavailable_mad = {}

    baselines = defaultdict(dict)

    for (target, metric), baseline in fitted.mad_baselines.items():
        baselines[target][metric] = baseline

    for target, models in baselines.items():
        examples = targets[target]

        labels = [int(example.label == "anomaly") for example in examples]

        if set(labels) != {0, 1}:
            unavailable_mad[target] = "missing_validation_classes"
            continue

        scores = []

        for example in examples:
            values = [
                baseline.score(example.window.metrics[metric])
                for metric, baseline in models.items()
            ]

            score = None if any(value is None for value in values) else max(values)

            scores.append(score)

        valid_labels = {
            label
            for label, score in zip(labels, scores, strict=True)
            if score is not None
        }

        if valid_labels != {0, 1}:
            unavailable_mad[target] = "insufficient_valid_scores"
            continue

        mad_thresholds[target] = select_mad_threshold(
            labels,
            scores,
            MAD_CANDIDATES,
        )

    return CalibratedCloudLabModels(
        if_thresholds,
        mad_thresholds,
        unavailable_mad,
    )
