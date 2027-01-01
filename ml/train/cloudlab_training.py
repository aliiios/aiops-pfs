from collections import defaultdict
from dataclasses import dataclass

import pandas as pd

from ml.src.dataset_loader import DatasetExample
from ml.src.feature_extraction import FEATURE_NAMES, extract_feature_vector
from ml.src.isolation_forest import IsolationForestModel, fit_isolation_forest
from ml.src.robust_baseline import MADBaseline, fit_mad


@dataclass(frozen=True)
class FittedCloudLabModels:
    if_models: dict[str, IsolationForestModel]
    mad_baselines: dict[tuple[str, str], MADBaseline]
    unavailable_mad: dict[tuple[str, str], str]


def fit_cloudlab_training(
    train: tuple[DatasetExample, ...],
    *,
    random_seed: int = 42,
    min_samples: int = 5,
    development_profile: str | None = None,
) -> FittedCloudLabModels:
    """Fit healthy models, optionally for one offline development profile."""
    if development_profile is not None and development_profile not in FEATURE_NAMES:
        raise ValueError("Unsupported development profile")
    if not train:
        raise ValueError("Empty training partition")

    profile_vectors = defaultdict(list)
    metric_values = defaultdict(list)

    for example in train:
        window = example.window

        if (
            example.label != "normal"
            or example.phase is not None
            or window.quality != "valid"
        ):
            raise ValueError("Training requires valid healthy windows")

        vector = extract_feature_vector(window)

        if vector is None:
            raise ValueError("Invalid training feature vector")

        profile_vectors[vector.profile].append(vector.values)

        metrics = ["cpu_pct"]

        if vector.profile == "host":
            metrics.append("disk_pct")

        for metric in metrics:
            metric_values[window.target_id, metric].append(window.metrics[metric])

    required_profiles = (
        set(FEATURE_NAMES) if development_profile is None else {development_profile}
    )

    if set(profile_vectors) != required_profiles:
        if development_profile is None:
            raise ValueError("Both training profiles are required")

        raise ValueError("Training data must match the development profile")

    if_models = {}

    for profile in sorted(required_profiles):
        names = FEATURE_NAMES[profile]

        frame = pd.DataFrame(
            profile_vectors[profile],
            columns=list(names),
        )

        if_models[profile] = fit_isolation_forest(
            frame,
            random_seed=random_seed,
        )

    mad_baselines = {}
    unavailable_mad = {}

    for key, values in sorted(metric_values.items()):
        if len(values) < min_samples:
            unavailable_mad[key] = "insufficient_samples"
            continue

        baseline = fit_mad(values, min_samples=min_samples)

        if baseline.mad == 0:
            unavailable_mad[key] = "zero_dispersion"
            continue

        mad_baselines[key] = baseline

    return FittedCloudLabModels(
        if_models,
        mad_baselines,
        unavailable_mad,
    )
