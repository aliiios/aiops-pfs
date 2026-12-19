import pytest

from ml.eval.calibration import select_mad_threshold


def test_select_best_threshold():
    result = select_mad_threshold(
        labels=[0, 0, 1, 1],
        scores=[0.5, 2.0, 3.0, 5.0],
        candidates=[1.0, 2.5, 4.0],
    )

    assert result.threshold == 2.5
    assert result.metrics.f1 == 1.0


def test_deterministic_tie_break():
    result = select_mad_threshold(
        labels=[0, 1],
        scores=[0.0, 10.0],
        candidates=[2.0, 3.0, 4.0],
    )

    assert result.threshold == 4.0


def test_unknown_scores():
    result = select_mad_threshold(
        labels=[0, 1, 0, 1],
        scores=[0.2, 5.0, None, None],
        candidates=[2.0, 3.0],
    )

    assert result.metrics.unknown == 2
    assert result.metrics.coverage == 0.5


def test_requires_both_classes():
    with pytest.raises(ValueError):
        select_mad_threshold(
            labels=[0, 0],
            scores=[0.1, 0.2],
            candidates=[3.5],
        )


@pytest.mark.parametrize(
    "score",
    [float("nan"), float("inf"), -1.0],
)
def test_invalid_scores(score):
    with pytest.raises(ValueError):
        select_mad_threshold(
            labels=[0, 1],
            scores=[0.1, score],
            candidates=[3.5],
        )


@pytest.mark.parametrize(
    "candidates",
    [[], [0.0], [float("nan")]],
)
def test_invalid_candidates(candidates):
    with pytest.raises(ValueError):
        select_mad_threshold(
            labels=[0, 1],
            scores=[0.1, 5.0],
            candidates=candidates,
        )


def test_invalid_lengths():
    with pytest.raises(ValueError):
        select_mad_threshold(
            labels=[0, 1],
            scores=[0.1],
            candidates=[3.5],
        )
