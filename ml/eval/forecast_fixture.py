from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import numpy as np

from ml.src.forecasting import DiskObservation


@dataclass(frozen=True)
class DiskRun:
    run_id: str
    partition: str
    scenario: str
    observations: tuple[DiskObservation, ...]


def build_forecast_runs(seed: int = 42) -> list[DiskRun]:
    """Build independent synthetic disk telemetry runs."""
    rng = np.random.default_rng(seed)

    scenarios = (
        "healthy",
        "increasing",
        "decreasing",
        "sudden_increase",
        "missing_data",
    )

    runs = []

    for partition in ("validation", "test"):
        for scenario in scenarios:
            start = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(hours=len(runs))

            observations = []

            for index in range(30):
                if scenario == "healthy":
                    value = 48.0

                elif scenario == "increasing":
                    value = 54.0 + 1.5 * index

                elif scenario == "decreasing":
                    value = 92.0 - 1.7 * index

                elif scenario == "sudden_increase":
                    value = 68.0 if index < 14 else 90.0

                else:
                    value = 55.0 + 0.5 * index

                value += float(rng.normal(0, 0.3))
                value = max(0.0, min(100.0, value))

                missing = scenario == "missing_data" and index == 12

                observations.append(
                    DiskObservation(
                        timestamp=start + timedelta(minutes=index),
                        value=None if missing else value,
                        quality_ok=not missing,
                    )
                )

            runs.append(
                DiskRun(
                    run_id=f"{partition}-{scenario}",
                    partition=partition,
                    scenario=scenario,
                    observations=tuple(observations),
                )
            )

    return runs


if __name__ == "__main__":
    runs = build_forecast_runs()

    print("SYNTHETIC FORECAST DATASET")
    print("Runs:", len(runs))
    print(
        "Observations:",
        sum(len(run.observations) for run in runs),
    )

    for run in runs:
        print(
            run.run_id,
            len(run.observations),
            run.observations[0].timestamp.isoformat(),
        )
