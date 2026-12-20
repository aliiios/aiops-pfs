from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import pairwise
from math import sqrt
from numbers import Real

from ml.eval.forecast_fixture import (
    DiskRun,
    build_forecast_runs,
)
from ml.src.forecasting import (
    DiskObservation,
    ForecastConfig,
    ForecastResult,
    forecast_disk,
    load_forecast_config,
)


@dataclass(frozen=True)
class ForecastRow:
    run_id: str
    partition: str
    scenario: str
    window_end: datetime
    future_ts: datetime
    current_value: float | None
    actual: float | None
    prediction: ForecastResult


@dataclass(frozen=True)
class ForecastMetrics:
    candidates: int
    evaluated: int
    missing_ground_truth: int
    unknown: int
    mae: float | None
    rmse: float | None
    coverage: float


def observed_value(
    observation: DiskObservation,
) -> float | None:
    value = observation.value

    if (
        observation.quality_ok is True
        and isinstance(value, Real)
        and not isinstance(value, bool)
        and 0 <= value <= 100
    ):
        return float(value)

    return None


def evaluate_run(
    run: DiskRun,
    config: ForecastConfig,
) -> list[ForecastRow]:
    """Evaluate forecasts without accessing future features."""
    observations = run.observations

    interval = timedelta(seconds=config.sampling_interval_s)

    for observation in observations:
        if observation.timestamp.utcoffset() != timedelta(0):
            raise ValueError("Expected UTC timestamps")

    for previous, current in pairwise(observations):
        if current.timestamp - previous.timestamp != interval:
            raise ValueError("Run must have regular timestamps")

    horizon_steps = config.horizon_s // config.sampling_interval_s

    rows = []

    for index in range(
        config.history_samples - 1,
        len(observations) - horizon_steps,
    ):
        history = list(observations[index - config.history_samples + 1 : index + 1])

        current = observations[index]
        future = observations[index + horizon_steps]

        for method in ("persistence", "linear"):
            prediction = forecast_disk(
                history,
                method=method,
                config=config,
            )

            rows.append(
                ForecastRow(
                    run_id=run.run_id,
                    partition=run.partition,
                    scenario=run.scenario,
                    window_end=current.timestamp,
                    future_ts=future.timestamp,
                    current_value=observed_value(current),
                    actual=observed_value(future),
                    prediction=prediction,
                )
            )

    return rows


def summarize_forecasts(
    rows: list[ForecastRow],
) -> ForecastMetrics:
    """Calculate errors for one forecasting method."""
    missing_ground_truth = 0
    unknown = 0
    errors = []

    for row in rows:
        if row.actual is None:
            missing_ground_truth += 1
            continue

        predicted = row.prediction.value

        if row.prediction.quality != "valid" or predicted is None:
            unknown += 1
            continue

        errors.append(predicted - row.actual)

    evaluated = len(errors)
    known_ground_truth = len(rows) - missing_ground_truth

    return ForecastMetrics(
        candidates=len(rows),
        evaluated=evaluated,
        missing_ground_truth=missing_ground_truth,
        unknown=unknown,
        mae=(sum(abs(error) for error in errors) / evaluated if evaluated else None),
        rmse=(
            sqrt(sum(error**2 for error in errors) / evaluated) if evaluated else None
        ),
        coverage=(evaluated / known_ground_truth if known_ground_truth else 0.0),
    )


def main():
    config = load_forecast_config("ml/configs/forecast.json")

    runs = build_forecast_runs(seed=42)

    rows = [row for run in runs for row in evaluate_run(run, config)]

    print("SYNTHETIC FORECAST EVALUATION")

    for partition in ("validation", "test"):
        for method in ("persistence", "linear"):
            selected = [
                row
                for row in rows
                if row.partition == partition and row.prediction.method == method
            ]

            metrics = summarize_forecasts(selected)

            print(f"\n{partition.upper()} - {method}")
            print("Candidates:", metrics.candidates)
            print("Evaluated:", metrics.evaluated)
            print(
                "Missing ground truth:",
                metrics.missing_ground_truth,
            )
            print("Unknown:", metrics.unknown)
            print(f"MAE: {metrics.mae:.4f}")
            print(f"RMSE: {metrics.rmse:.4f}")
            print(f"Coverage: {metrics.coverage:.4%}")


if __name__ == "__main__":
    main()
