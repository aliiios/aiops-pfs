import pytest

from ml.src.baselines import threshold_alert, threshold_score


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (40.0, -40.0),
        (79.0, -1.0),
        (80.0, 0.0),
        (95.0, 15.0),
    ],
)
def test_threshold_score(value, expected):
    assert threshold_score(value, threshold=80.0) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (79.0, False),
        (80.0, True),
        (95.0, True),
    ],
)
def test_threshold_alert(value, expected):
    assert threshold_alert(value, threshold=80.0) is expected


@pytest.mark.parametrize(
    "value",
    [None, float("nan"), float("inf"), -1.0, 101.0, True, "80"],
)
def test_invalid_data_returns_unknown(value):
    assert threshold_score(value, threshold=80.0) is None
    assert threshold_alert(value, threshold=80.0) is None


@pytest.mark.parametrize(
    "threshold",
    [-1.0, 101.0, float("nan"), None],
)
def test_invalid_threshold_raises_error(threshold):
    with pytest.raises(ValueError):
        threshold_score(50.0, threshold=threshold)
