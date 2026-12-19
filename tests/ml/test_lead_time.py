from datetime import UTC, datetime, timedelta

from ml.eval.evaluate_lead_time import (
    evaluate_early_warnings,
)
from ml.eval.forecast_fixture import DiskRun
from ml.src.forecasting import (
    DiskObservation,
    ForecastConfig,
)


def make_run(values):
    start = datetime(2026, 1, 1, tzinfo=UTC)

    return DiskRun(
        run_id="test-run",
        partition="test",
        scenario="custom",
        observations=tuple(
            DiskObservation(
                timestamp=start + timedelta(minutes=index),
                value=value,
                quality_ok=value is not None,
            )
            for index, value in enumerate(values)
        ),
    )


def test_linear_anticipates_gradual_crossing():
    run = make_run([60 + 2 * index for index in range(18)])

    result = evaluate_early_warnings(
        run,
        ForecastConfig(),
        method="linear",
    )

    assert result.observed_crossings == 1
    assert result.detected_crossings == 1
    assert result.missed_crossings == 0
    assert result.lead_times_s == (300.0,)
    assert result.mean_lead_time_s == 300.0

    # Multiple warnings must represent one detected event.
    assert result.matched_warning_windows > 1


def test_persistence_misses_gradual_crossing():
    run = make_run([60 + 2 * index for index in range(18)])

    result = evaluate_early_warnings(
        run,
        ForecastConfig(),
        method="persistence",
    )

    assert result.observed_crossings == 1
    assert result.detected_crossings == 0
    assert result.missed_crossings == 1
    assert result.mean_lead_time_s is None


def test_healthy_disk_has_no_warning():
    result = evaluate_early_warnings(
        make_run([45.0] * 20),
        ForecastConfig(),
        method="linear",
    )

    assert result.observed_crossings == 0
    assert result.warning_windows == 0
    assert result.false_warning_windows == 0


def test_false_warning():
    run = make_run([65, 67, 69, 71, 73, 75] + [70] * 12)

    result = evaluate_early_warnings(
        run,
        ForecastConfig(),
        method="linear",
    )

    assert result.observed_crossings == 0
    assert result.false_warning_windows >= 1

    assert (
        result.warning_windows
        == result.matched_warning_windows
        + result.false_warning_windows
        + result.unknown_warning_windows
    )


def test_unknown_future_not_counted_as_false_warning():
    run = make_run([65, 67, 69, 71, 73, 75, None] + [85] * 12)

    result = evaluate_early_warnings(
        run,
        ForecastConfig(),
        method="linear",
    )

    assert result.unknown_warning_windows >= 1
    assert result.false_warning_windows == 0


def test_crossing_without_forecast_opportunity():
    run = make_run([70, 85] + [85] * 16)

    result = evaluate_early_warnings(
        run,
        ForecastConfig(),
        method="linear",
    )

    assert result.observed_crossings == 1
    assert result.unassessable_crossings == 1
    assert result.missed_crossings == 0


def test_unexpected_sudden_increase():
    run = make_run([68.0] * 10 + [90.0] * 10)

    result = evaluate_early_warnings(
        run,
        ForecastConfig(),
        method="linear",
    )

    assert result.observed_crossings == 1
    assert result.detected_crossings == 0
    assert result.missed_crossings == 1
