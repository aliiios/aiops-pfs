from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from math import isfinite

HOST_METRICS = (
    "cpu_pct",
    "ram_pct",
    "disk_pct",
    "net_rx_Bps",
    "net_tx_Bps",
    "net_err_ps",
    "uptime_s",
)

LAB_API_METRICS = (
    "cpu_pct",
    "ram_pct",
    "latency_ms",
    "err_pct",
    "availability",
)

ALL_METRICS = HOST_METRICS + (
    "latency_ms",
    "err_pct",
    "availability",
)

PROFILE_METRICS = {
    "host": HOST_METRICS,
    "lab_api": LAB_API_METRICS,
}

TARGET_PROFILES = {
    "s1.host": "host",
    "s2.host": "host",
    "s3.host": "host",
    "s3.lab-api": "lab_api",
}

PERCENT_METRICS = (
    "cpu_pct",
    "ram_pct",
    "disk_pct",
    "err_pct",
)


@dataclass(frozen=True)
class FeatureWindow:
    target_id: str
    profile: str
    window_end: datetime
    ingested_at: datetime
    quality: str
    schema_version: int
    metrics: dict[str, float | int | None]
    counts: dict[str, int]


def _timestamp(value, name):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)

    if not isinstance(value, datetime):
        raise TypeError(f"Invalid timestamp: {name}")

    if value.utcoffset() != timedelta(0):
        raise ValueError(f"{name} must be UTC")

    return value.astimezone(UTC)


def _metric_value(name, value):
    if value is None:
        return None

    if name == "availability":
        if type(value) is not int or value not in (0, 1):
            raise ValueError("Invalid availability")
        return value

    if type(value) not in (int, float):
        raise ValueError(f"Invalid numeric type: {name}")

    try:
        value = float(value)
    except OverflowError as exc:
        raise ValueError(f"Invalid numeric value: {name}") from exc

    if not isfinite(value) or value < 0:
        raise ValueError(f"Invalid numeric value: {name}")

    if name in PERCENT_METRICS and value > 100:
        raise ValueError(f"Invalid percentage: {name}")

    return value


def validate_feature_window(
    row: Mapping[str, object],
) -> FeatureWindow:
    """Validate an M2 SQL/ML v1 feature window."""

    if not isinstance(row, Mapping):
        raise TypeError("Feature window must be an object")

    required_fields = {
        "target_id",
        "window_end",
        "ingested_at",
        "schema_version",
        "quality",
        "counts",
        *ALL_METRICS,
    }

    missing_fields = required_fields - row.keys()

    if missing_fields:
        raise ValueError(f"Missing fields: {sorted(missing_fields)}")

    version = row["schema_version"]

    if type(version) is not int or version != 1:
        raise ValueError("Unsupported schema version")

    target_id = row["target_id"]

    if not isinstance(target_id, str) or target_id not in TARGET_PROFILES:
        raise ValueError("Unknown target")

    profile = TARGET_PROFILES[target_id]
    applicable = PROFILE_METRICS[profile]

    window_end = _timestamp(
        row["window_end"],
        "window_end",
    )

    ingested_at = _timestamp(
        row["ingested_at"],
        "ingested_at",
    )

    if window_end.second or window_end.microsecond:
        raise ValueError("Window must end on a minute boundary")

    counts = row["counts"]

    if not isinstance(counts, Mapping):
        raise TypeError("Invalid counts object")

    if set(counts) != set(applicable):
        raise ValueError("Counts do not match metric profile")

    metrics = {}

    for name in ALL_METRICS:
        value = _metric_value(name, row[name])

        if name not in applicable:
            if value is not None:
                raise ValueError(f"Non-applicable metric: {name}")
        else:
            count = counts[name]

            if type(count) is not int or not 0 <= count <= 4:
                raise ValueError(f"Invalid sample count: {name}")

            if (value is None) != (count == 0):
                raise ValueError(f"Inconsistent value/count: {name}")

        metrics[name] = value

    if all(counts[name] >= 3 for name in applicable):
        expected_quality = "valid"
    elif any(counts[name] > 0 for name in applicable):
        expected_quality = "partial"
    else:
        expected_quality = "missing"

    if row["quality"] != expected_quality:
        raise ValueError("Inconsistent window quality")

    return FeatureWindow(
        target_id=target_id,
        profile=profile,
        window_end=window_end,
        ingested_at=ingested_at,
        quality=expected_quality,
        schema_version=version,
        metrics=metrics,
        counts=dict(counts),
    )
