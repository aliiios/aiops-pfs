import pytest

from ml.eval.metrics import evaluate_binary


def test_confusion_matrix():
    result = evaluate_binary(
        [1, 0, 0, 1, 1, 0],
        [True, False, True, False, True, False],
    )

    assert result.tp == 2
    assert result.tn == 2
    assert result.fp == 1
    assert result.fn == 1
    assert result.evaluated == 6
    assert result.precision == pytest.approx(2 / 3)
    assert result.recall == pytest.approx(2 / 3)
    assert result.f1 == pytest.approx(2 / 3)


def test_perfect_detection():
    result = evaluate_binary(
        [0, 1, 0, 1],
        [False, True, False, True],
    )

    assert result.precision == 1.0
    assert result.recall == 1.0
    assert result.f1 == 1.0


def test_unknown_predictions():
    result = evaluate_binary(
        [0, 1, 0, 1],
        [False, True, None, None],
    )

    assert result.unknown == 2
    assert result.evaluated == 2
    assert result.coverage == 0.5


def test_all_unknown():
    result = evaluate_binary(
        [0, 1],
        [None, None],
    )

    assert result.coverage == 0.0
    assert result.evaluated == 0
    assert result.f1 is None


def test_no_detected_anomalies():
    result = evaluate_binary(
        [1, 1, 0],
        [False, False, False],
    )

    assert result.fn == 2
    assert result.precision == 0.0
    assert result.recall == 0.0
    assert result.f1 == 0.0


def test_invalid_lengths():
    with pytest.raises(ValueError):
        evaluate_binary([0, 1], [True])


def test_invalid_label():
    with pytest.raises(ValueError):
        evaluate_binary([2], [True])


def test_invalid_prediction():
    with pytest.raises(ValueError):
        evaluate_binary([1], ["alert"])
