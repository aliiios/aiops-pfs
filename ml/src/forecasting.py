import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from math import isfinite
from numbers import Real
from pathlib import Path
from statistics import mean


@dataclass(frozen=True)
class ForecastConfig:
    sampling_interval_s: int = 60
    history_samples: int = 6
    horizon_s: int = 300
    threshold_pct: float = 80.0

    def __post_init__(self):
        if type(self.sampling_interval_s) is not int:
            raise TypeError("Sampling interval must be an integer")

        if self.sampling_interval_s != 60:
            raise ValueError("Sampling interval must be 60 seconds")

        if type(self.history_samples) is not int:
            raise TypeError("History size must be an integer")

        if self.history_samples < 2:
            raise ValueError("At least two observations are required")

        if type(self.horizon_s) is not int:
            raise TypeError("Horizon must be an integer")

        if self.horizon_s != 300:
            raise ValueError("Forecast horizon must be 300 seconds")

        if self.threshold_pct is None:
            raise ValueError("Missing threshold")

        if not _valid_percentage(self.threshold_pct):
            raise ValueError("Invalid disk threshold")


def load_forecast_config(path: str | Path) -> ForecastConfig:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))

    return ForecastConfig(
        sampling_interval_s=raw["sampling_interval_s"],
        history_samples=raw["history_samples"],
        horizon_s=raw["horizon_s"],
        threshold_pct=raw["threshold_pct"],
    )


@dataclass(frozen=True)
class DiskObservation:
    timestamp: datetime
    value: float | None
    quality_ok: bool = True


@dataclass(frozen=True)
class ForecastResult:
    method: str
    value: float | None
    eta_s: float | None
    breach_predicted: bool | None
    quality: str
    slope_pct_s: float | None


def _valid_percentage(value):
    return isinstance(value, Real) and not isinstance(value, bool) and 0 <= value <= 100


def _unknown(method, quality):
    return ForecastResult(
        method=method,
        value=None,
        eta_s=None,
        breach_predicted=None,
        quality=quality,
        slope_pct_s=None,
    )


def forecast_disk(
    history: list[DiskObservation],
    *,
    method: str,
    config: ForecastConfig,
) -> ForecastResult:
    """Forecast disk utilization on an eligible history window."""
    if method not in ("persistence", "linear"):
        raise ValueError("Unknown forecasting method")

    valid = [
        observation
        for observation in history
        if observation.quality_ok is True and _valid_percentage(observation.value)
    ]

    if not valid:
        return _unknown(method, "missing")

    if len(history) != config.history_samples or len(valid) != len(history):
        return _unknown(method, "partial")

    for observation in history:
        timestamp = observation.timestamp

        if not isinstance(timestamp, datetime) or timestamp.utcoffset() != timedelta(0):
            return _unknown(method, "partial")

    expected_interval = timedelta(seconds=config.sampling_interval_s)

    for previous, current in zip(
        history,
        history[1:],
    ):
        if current.timestamp - previous.timestamp != expected_interval:
            return _unknown(method, "partial")

    values = [float(observation.value) for observation in history]

    current = values[-1]

    slope = 0.0
    eta = None

    if method == "linear":
        times = [index * config.sampling_interval_s for index in range(len(values))]

        x_mean = mean(times)
        y_mean = mean(values)

        numerator = sum(
            (x - x_mean) * (y - y_mean) for x, y in zip(times, values, strict=True)
        )

        denominator = sum((x - x_mean) ** 2 for x in times)

        slope = numerator / denominator

        if slope > 0:
            eta = max(
                0.0,
                (config.threshold_pct - current) / slope,
            )

            if not isfinite(eta):
                eta = None

    predicted = current + slope * config.horizon_s

    predicted = max(0.0, min(100.0, predicted))

    return ForecastResult(
        method=method,
        value=predicted,
        eta_s=eta,
        breach_predicted=predicted >= config.threshold_pct,
        quality="valid",
        slope_pct_s=slope,
    )
