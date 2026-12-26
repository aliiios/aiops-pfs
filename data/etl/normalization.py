"""Normalize raw samples into SQL/ML v1 feature windows."""

import math

from collections.abc import Mapping
from datetime import datetime, timezone
from statistics import fmean

from data.etl.catalog import Catalog, MetricSpec


class NormalizationError(ValueError):
    """Raised when feature normalization fails."""


def normalize_value(
    value: float | int | None,
    metric: MetricSpec,
) -> float | None:
    """Reject missing, non-finite and out-of-range values."""

    if value is None:
        return None

    if type(value) not in (int, float):
        return None

    try:
        value = float(value)

    except OverflowError:
        return None

    if not math.isfinite(value):
        return None

    if value < 0:
        return None

    if metric.bounds is not None:

        minimum, maximum = metric.bounds

        if not minimum <= value <= maximum:
            return None

    if metric.allowed_values is not None:

        if value not in metric.allowed_values:
            return None

    return value


def aggregate_metric(
    samples: Mapping[float, float | None],
    metric: MetricSpec,
    window_end: int,
    window_s: int,
    expected_samples: int,
) -> tuple[float | int | None, int]:
    """Aggregate usable samples inside (start, end].

    expected_samples is the nominal scrape count, not a maximum:
    scrape scheduling jitter can legitimately add a sample to a window.
    """

    window_start = window_end - window_s

    usable = []

    for timestamp, raw_value in samples.items():

        if (
            type(timestamp) not in (int, float)
            or not math.isfinite(timestamp)
        ):
            raise NormalizationError(
                "Invalid sample timestamp"
            )

        if not window_start < timestamp <= window_end:
            continue

        value = normalize_value(
            raw_value,
            metric,
        )

        if value is not None:
            usable.append(value)

    count = len(usable)

    if count == 0:
        return None, 0

    if metric.aggregation == "minimum":
        value = min(usable)

    elif metric.aggregation == "average":
        value = fmean(usable)

    else:
        raise NormalizationError(
            "Unsupported aggregation method"
        )

    if not math.isfinite(value):
        raise NormalizationError(
            "Non-finite aggregated value"
        )

    if metric.unit == "binary":

        # SQL availability is SMALLINT, not FLOAT.
        value = int(value)

    return value, count


def build_feature_window(
    catalog: Catalog,
    target_id: str,
    window_end: int,
    samples_by_metric: Mapping[
        str, Mapping[float, float | None]
    ],
    ingested_at: datetime | None = None,
) -> dict:
    """Build a PostgreSQL-compatible feature window."""

    if target_id not in catalog.targets:
        raise NormalizationError(
            f"Unknown target: {target_id}"
        )

    if (
        type(window_end) is not int
        or window_end % catalog.aggregation.step_s != 0
    ):
        raise NormalizationError(
            "Window must be minute-aligned"
        )

    if ingested_at is None:
        ingested_at = datetime.now(timezone.utc)

    if ingested_at.utcoffset() is None:
        raise NormalizationError(
            "ingested_at must be timezone-aware"
        )

    ingested_at = ingested_at.astimezone(timezone.utc)

    target = catalog.targets[target_id]

    profile = catalog.profiles[
        target.metric_profile
    ]

    # Initialize all metrics with NULL.
    values = {
        name: None
        for name in catalog.metrics
    }

    counts = {}

    # Only applicable metrics contribute to quality.
    for name in profile.required_metrics:

        samples = samples_by_metric.get(name, {})

        value, count = aggregate_metric(
            samples=samples,
            metric=catalog.metrics[name],
            window_end=window_end,
            window_s=catalog.aggregation.window_s,
            expected_samples=(
                catalog.aggregation.expected_samples
            ),
        )

        values[name] = value
        counts[name] = count

    minimum_samples = (
        catalog.aggregation.minimum_samples
    )

    if all(
        count >= minimum_samples
        for count in counts.values()
    ):
        quality = "valid"

    elif any(count > 0 for count in counts.values()):
        quality = "partial"

    else:
        quality = "missing"

    return {
        "target_id": target_id,

        "window_end": datetime.fromtimestamp(
            window_end,
            timezone.utc,
        ),

        **values,

        "counts": counts,
        "quality": quality,
        "schema_version": catalog.schema_version,
        "ingested_at": ingested_at,
    }
