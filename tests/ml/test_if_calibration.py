import pytest

from ml.eval.calibrate_isolation_forest import (
    calibrate_fixture,
    predict_from_scores,
    select_if_threshold,
)
from ml.eval.synthetic_fixture import build_synthetic_fixture
from ml.train.train_isolation_forest import fit_fixture_model


def test_negative_threshold_supported():
    result = select_if_threshold(
        [0, 0, 1, 1],
        [-0.3, -0.2, -0.1, 0.2],
    )

    assert result.threshold == pytest.approx(-0.1)
    assert result.metrics.f1 == 1.0


def test_unknown_scores():
    result = select_if_threshold(
        [0, 0, 1, 1, 0],
        [-0.3, -0.2, -0.1, 0.2, None],
    )

    assert result.metrics.unknown == 1
    assert result.metrics.coverage == pytest.approx(0.8)


def test_threshold_equality():
    assert predict_from_scores(
        [-0.1, 0.0, 0.1, None],
        threshold=0.0,
    ) == [False, True, True, None]


def test_tied_scores():
    result = select_if_threshold(
        [0, 1],
        [0.1, 0.1],
    )

    assert result.threshold == pytest.approx(0.1)
    assert result.metrics.f1 == pytest.approx(2 / 3)


@pytest.mark.parametrize(
    "invalid_score",
    [float("nan"), float("inf"), float("-inf")],
)
def test_invalid_scores(invalid_score):
    with pytest.raises(ValueError):
        select_if_threshold(
            [0, 1],
            [0.0, invalid_score],
        )


def test_requires_both_classes():
    with pytest.raises(ValueError):
        select_if_threshold(
            [0, 0],
            [-0.1, 0.1],
        )


def test_invalid_lengths():
    with pytest.raises(ValueError):
        select_if_threshold(
            [0, 1],
            [0.0],
        )


def test_test_partition_does_not_change_threshold():
    original = build_synthetic_fixture()

    model = fit_fixture_model(original)

    modified = original.copy()

    test_rows = modified["partition"] == "test"

    modified.loc[test_rows, "cpu_pct"] = 99.0
    modified.loc[test_rows, "disk_pct"] = 99.0
    modified.loc[test_rows, "cpu_label"] = 1
    modified.loc[test_rows, "disk_label"] = 1

    first = calibrate_fixture(original, model)
    second = calibrate_fixture(modified, model)

    assert first == second
