import pytest

from ml.src.robust_baseline import fit_mad


def test_fit_median_and_mad():
    model = fit_mad([18, 19, 20, 21, 22])

    assert model.center == 20
    assert model.mad == 1
    assert model.n_samples == 5


def test_score_at_median():
    model = fit_mad([18, 19, 20, 21, 22])

    assert model.score(20) == 0


def test_absolute_score():
    model = fit_mad([18, 19, 20, 21, 22])

    assert model.score(26) == pytest.approx(4.0469385)
    assert model.score(14) == pytest.approx(4.0469385)


def test_increasing_deviation_increases_score():
    model = fit_mad([18, 19, 20, 21, 22])

    assert model.score(30) > model.score(25)


def test_threshold_detection():
    model = fit_mad([18, 19, 20, 21, 22])

    assert model.alert(20, threshold=3.5) is False
    assert model.alert(26, threshold=3.5) is True


def test_constant_training_values():
    model = fit_mad([20, 20, 20, 20, 20])

    assert model.mad == 0
    assert model.score(20) is None
    assert model.alert(95, threshold=3.5) is None


@pytest.mark.parametrize(
    "value",
    [None, float("nan"), float("inf"), True, "20"],
)
def test_invalid_observation(value):
    model = fit_mad([18, 19, 20, 21, 22])

    assert model.score(value) is None


def test_insufficient_training_data():
    with pytest.raises(ValueError):
        fit_mad([18, 19])


def test_invalid_training_data():
    with pytest.raises(ValueError):
        fit_mad([18, 19, 20, 21, float("nan")])


def test_inference_does_not_refit_model():
    model = fit_mad([18, 19, 20, 21, 22])

    model.score(95)

    assert model.center == 20
    assert model.mad == 1
    assert model.n_samples == 5


@pytest.mark.parametrize(
    "threshold",
    [0, -1, float("nan"), float("inf"), None],
)
def test_invalid_mad_threshold(threshold):
    model = fit_mad([18, 19, 20, 21, 22])

    with pytest.raises(ValueError):
        model.alert(25, threshold=threshold)
