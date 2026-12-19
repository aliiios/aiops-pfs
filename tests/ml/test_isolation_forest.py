import math

import numpy as np
import pandas as pd
import pytest

from ml.eval.synthetic_fixture import build_synthetic_fixture
from ml.src.isolation_forest import fit_isolation_forest
from ml.train.train_isolation_forest import (
    fit_fixture_model,
    select_healthy_training,
)


@pytest.fixture(scope="module")
def model():
    return fit_fixture_model(build_synthetic_fixture())


def test_healthy_training_only():
    data = build_synthetic_fixture()

    data.loc[0, "cpu_label"] = 1
    data.loc[1, "quality_ok"] = False

    healthy = select_healthy_training(data)

    assert len(healthy) == 58
    assert tuple(healthy.columns) == ("cpu_pct", "disk_pct")


def test_training_excludes_validation_and_test():
    original = build_synthetic_fixture()
    modified = original.copy()

    evaluation = modified["partition"] != "train"

    modified.loc[evaluation, "cpu_pct"] = 99.0
    modified.loc[evaluation, "disk_pct"] = 99.0

    first = fit_fixture_model(original)
    second = fit_fixture_model(modified)

    probe = pd.DataFrame(
        {
            "cpu_pct": [25.0, 95.0],
            "disk_pct": [45.0, 90.0],
        }
    )

    assert first.score_windows(probe, quality_ok=[True, True]) == second.score_windows(
        probe, quality_ok=[True, True]
    )


def test_score_direction(model):
    features = pd.DataFrame(
        {
            "cpu_pct": [25.0, 95.0],
            "disk_pct": [45.0, 45.0],
        }
    )

    scores = model.score_windows(features, quality_ok=[True, True])

    expected = -model.pipeline.decision_function(features.to_numpy())

    np.testing.assert_allclose(scores, expected)

    assert scores[1] > scores[0]


@pytest.mark.parametrize(
    "value",
    [None, float("nan"), float("inf"), True, "65"],
)
def test_invalid_observation_returns_unknown(model, value):
    features = pd.DataFrame(
        {
            "cpu_pct": [value],
            "disk_pct": [45.0],
        }
    )

    assert model.score_windows(features, quality_ok=[True]) == [None]


def test_bad_quality_returns_unknown(model):
    features = pd.DataFrame(
        {
            "cpu_pct": [25.0],
            "disk_pct": [45.0],
        }
    )

    assert model.score_windows(features, quality_ok=[False]) == [None]


def test_invalid_feature_order(model):
    features = pd.DataFrame(
        {
            "disk_pct": [45.0],
            "cpu_pct": [25.0],
        }
    )

    with pytest.raises(ValueError):
        model.score_windows(features, quality_ok=[True])


def test_constant_features():
    features = pd.DataFrame(
        {
            "cpu_pct": [25.0] * 10,
            "disk_pct": [45.0] * 10,
        }
    )

    model = fit_isolation_forest(features)

    scores = model.score_windows(features, quality_ok=[True] * 10)

    assert all(math.isfinite(score) for score in scores)


def test_invalid_training_data():
    features = pd.DataFrame(
        {
            "cpu_pct": [25.0] * 9 + [float("nan")],
            "disk_pct": [45.0] * 10,
        }
    )

    with pytest.raises(ValueError):
        fit_isolation_forest(features)


def test_insufficient_training_data():
    features = pd.DataFrame(
        {
            "cpu_pct": [25.0],
            "disk_pct": [45.0],
        }
    )

    with pytest.raises(ValueError):
        fit_isolation_forest(features)
