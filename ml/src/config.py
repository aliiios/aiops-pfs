import json
from dataclasses import dataclass
from math import isfinite
from pathlib import Path


@dataclass(frozen=True)
class BaselineConfig:
    version: str
    status: str
    cpu_threshold_pct: float
    disk_threshold_pct: float
    mad_threshold: float
    mad_min_train_samples: int
    random_seed: int


def _number(value: object, name: str) -> float:
    """Validate and convert a finite JSON number."""
    if type(value) not in (int, float):
        raise ValueError(f"{name} must be a number")

    try:
        result = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} is too large") from exc

    if not isfinite(result):
        raise ValueError(f"{name} must be finite")

    return result


def _percentage(value: object, name: str) -> float:
    """Validate a percentage in the range [0, 100]."""
    result = _number(value, name)

    if not 0 <= result <= 100:
        raise ValueError(f"{name} must be between 0 and 100")

    return result


def load_baseline_config(path: str | Path) -> BaselineConfig:
    """Load and validate the baseline configuration."""
    with Path(path).open(encoding="utf-8") as file:
        raw = json.load(file)

    if not isinstance(raw, dict):
        raise ValueError("Expected a JSON object")  # noqa: TRY004

    try:
        version = raw["version"]
        status = raw["status"]
        static = raw["static_threshold_pct"]
        mad = raw["mad"]
        seed = raw["random_seed"]

        cpu = _percentage(static["cpu"], "CPU threshold")
        disk = _percentage(static["disk"], "Disk threshold")
        mad_threshold = _number(mad["threshold"], "MAD threshold")
        min_samples = mad["min_train_samples"]
    except (KeyError, TypeError) as exc:
        raise ValueError("Invalid configuration structure") from exc

    if not isinstance(version, str) or not version.strip():
        raise ValueError("Version must be a non-empty string")

    if status not in ("provisional", "calibrated"):
        raise ValueError("Invalid configuration status")

    if mad_threshold <= 0:
        raise ValueError("MAD threshold must be positive")

    if type(min_samples) is not int or min_samples < 2:
        raise ValueError("Minimum training samples must be an integer >= 2")

    if type(seed) is not int or not 0 <= seed <= 2**32 - 1:
        raise ValueError("Invalid random seed")

    return BaselineConfig(
        version=version,
        status=status,
        cpu_threshold_pct=cpu,
        disk_threshold_pct=disk,
        mad_threshold=mad_threshold,
        mad_min_train_samples=min_samples,
        random_seed=seed,
    )
