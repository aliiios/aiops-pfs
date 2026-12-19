from datetime import datetime, timedelta, timezone

import pytest

from ml.src.forecasting import (
    DiskObservation,
    ForecastConfig,
    forecast_disk,
    load_forecast_config,
)


def history_from(values):
    start = datetime(
        2026,
        1,
        1,
        tzinfo=timezone.utc,
    )

    return [
        DiskObservation(
            timestamp=start + timedelta(minutes=index),
            value=value,
        )
        for index, value in enumerate(values)
    ]


def test_default_configuration():
    config = load_forecast_config("ml/configs/forecast.json")

    assert config.horizon_s == 300
    assert config.threshold_pct == 80
    assert config.history_samples == 6


def test_persistence():
    result = forecast_disk(
        history_from([65, 67, 69, 71, 73, 75]),
        method="persistence",
        config=ForecastConfig(),
    )

    assert result.value == 75
    assert result.eta_s is None
    assert result.breach_predicted is False


def test_linear_growth():
    result = forecast_disk(
        history_from([65, 67, 69, 71, 73, 75]),
        method="linear",
        config=ForecastConfig(),
    )

    assert result.value == pytest.approx(85)
    assert result.eta_s == pytest.approx(150)
    assert result.breach_predicted is True


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ([70, 75, 80, 85, 90, 95], 100),
        ([60, 50, 40, 30, 20, 10], 0),
    ],
)
def test_prediction_clamped(values, expected):
    result = forecast_disk(
        history_from(values),
        method="linear",
        config=ForecastConfig(),
    )

    assert result.value == expected


def test_constant_disk():
    result = forecast_disk(
        history_from([70] * 6),
        method="linear",
        config=ForecastConfig(),
    )

    assert result.value == 70
    assert result.slope_pct_s == 0
    assert result.eta_s is None


def test_negative_slope():
    result = forecast_disk(
        history_from([90, 88, 86, 84, 82, 80]),
        method="linear",
        config=ForecastConfig(),
    )

    assert result.value == pytest.approx(70)
    assert result.eta_s is None


def test_already_above_threshold_with_positive_slope():
    result = forecast_disk(
        history_from([75, 77, 79, 81, 83, 85]),
        method="linear",
        config=ForecastConfig(),
    )

    assert result.eta_s == 0
    assert result.breach_predicted is True


def test_threshold_equality():
    result = forecast_disk(
        history_from([80] * 6),
        method="persistence",
        config=ForecastConfig(),
    )

    assert result.breach_predicted is True


@pytest.mark.parametrize(
    "invalid",
    [None, float("nan"), float("inf"), -1, 101, True],
)
def test_invalid_data_returns_unknown(invalid):
    history = history_from([65, 67, invalid, 71, 73, 75])

    result = forecast_disk(
        history,
        method="linear",
        config=ForecastConfig(),
    )

    assert result.quality == "partial"
    assert result.value is None
    assert result.eta_s is None
    assert result.breach_predicted is None


def test_missing_data():
    result = forecast_disk(
        [],
        method="linear",
        config=ForecastConfig(),
    )

    assert result.quality == "missing"
    assert result.value is None


def test_timestamp_gap():
    history = history_from([65, 67, 69, 71, 73, 75])

    history[-1] = DiskObservation(
        history[-1].timestamp + timedelta(minutes=1),
        75,
    )

    result = forecast_disk(
        history,
        method="linear",
        config=ForecastConfig(),
    )

    assert result.quality == "partial"
    assert result.value is None


@pytest.mark.parametrize("threshold", [-1, 101, True])
def test_invalid_threshold(threshold):
    with pytest.raises(ValueError):
        ForecastConfig(threshold_pct=threshold)
