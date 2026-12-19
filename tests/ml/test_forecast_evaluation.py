from dataclasses import replace
from datetime import timedelta

import pytest

from ml.eval.evaluate_forecast import (
    evaluate_run,
    summarize_forecasts,
)
from ml.eval.forecast_fixture import build_forecast_runs
from ml.src.forecasting import ForecastConfig


def test_reproducibility():
    assert build_forecast_runs(42) == build_forecast_runs(42)


def test_dataset_size():
    runs = build_forecast_runs()

    assert len(runs) == 10
    assert sum(len(run.observations) for run in runs) == 300


def test_chronological_separation():
    runs = build_forecast_runs()

    validation = [run for run in runs if run.partition == "validation"]

    test = [run for run in runs if run.partition == "test"]

    assert max(run.observations[-1].timestamp for run in validation) < min(
        run.observations[0].timestamp for run in test
    )


def test_forecast_alignment():
    run = build_forecast_runs()[0]

    rows = evaluate_run(run, ForecastConfig())

    assert len(rows) == 40

    for row in rows:
        assert (row.future_ts - row.window_end) == timedelta(seconds=300)


def test_actual_value_alignment():
    run = build_forecast_runs()[0]

    rows = evaluate_run(run, ForecastConfig())

    assert rows[0].actual == run.observations[10].value


def test_no_future_data_leakage():
    original = build_forecast_runs()[0]

    changed = list(original.observations)

    changed[10] = replace(
        changed[10],
        value=99.0,
    )

    modified = replace(
        original,
        observations=tuple(changed),
    )

    first = evaluate_run(
        original,
        ForecastConfig(),
    )

    second = evaluate_run(
        modified,
        ForecastConfig(),
    )

    assert first[0].prediction == second[0].prediction
    assert first[1].prediction == second[1].prediction
    assert first[0].actual != second[0].actual


@pytest.mark.parametrize(
    "method",
    ["persistence", "linear"],
)
def test_missing_data_evaluation(method):
    runs = build_forecast_runs()

    rows = [
        row
        for run in runs
        if run.partition == "test"
        for row in evaluate_run(run, ForecastConfig())
        if row.prediction.method == method
    ]

    metrics = summarize_forecasts(rows)

    assert metrics.candidates == 100
    assert metrics.missing_ground_truth == 1
    assert metrics.unknown == 6
    assert metrics.evaluated == 93
    assert metrics.coverage == pytest.approx(93 / 99)


def test_identical_evaluation_windows():
    runs = build_forecast_runs()

    rows = [row for run in runs for row in evaluate_run(run, ForecastConfig())]

    persistence = [
        (row.run_id, row.window_end, row.actual)
        for row in rows
        if row.prediction.method == "persistence"
        and row.prediction.quality == "valid"
        and row.actual is not None
    ]

    linear = [
        (row.run_id, row.window_end, row.actual)
        for row in rows
        if row.prediction.method == "linear"
        and row.prediction.quality == "valid"
        and row.actual is not None
    ]

    assert persistence == linear


def test_empty_evaluation():
    metrics = summarize_forecasts([])

    assert metrics.evaluated == 0
    assert metrics.mae is None
    assert metrics.rmse is None
    assert metrics.coverage == 0
