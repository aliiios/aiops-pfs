"""Prometheus query_range client for AIOps M2."""

import math
from datetime import datetime, timezone
from typing import Any


WINDOW_SECONDS = 60
STEP_SECONDS = 60
GRACE_SECONDS = 15


class PrometheusError(Exception):
    """Raised when a Prometheus response is invalid."""


def last_closed_window(now: datetime | None = None) -> int:
    """Return the latest closed window timestamp after the grace period."""

    if now is None:
        now = datetime.now(timezone.utc)

    if now.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware")

    timestamp = now.timestamp() - GRACE_SECONDS

    return math.floor(timestamp / WINDOW_SECONDS) * WINDOW_SECONDS


def parse_matrix(
    payload: dict[str, Any],
) -> dict[str, dict[int, float | None]]:
    """Parse Prometheus matrix results by target and timestamp."""

    if not isinstance(payload, dict):
        raise PrometheusError("Invalid response format")

    if payload.get("status") != "success":
        raise PrometheusError(
            f"Prometheus query failed: "
            f"{payload.get('error', 'unknown error')}"
        )

    if payload.get("warnings"):
        raise PrometheusError(
            f"Prometheus warnings: {payload['warnings']}"
        )

    data = payload.get("data")

    if not isinstance(data, dict):
        raise PrometheusError("Missing response data")

    if data.get("resultType") != "matrix":
        raise PrometheusError("Expected matrix result type")

    result = data.get("result")

    if not isinstance(result, list):
        raise PrometheusError("Invalid matrix result")

    parsed = {}

    for series in result:

        if not isinstance(series, dict):
            raise PrometheusError("Invalid series")

        labels = series.get("metric")

        if not isinstance(labels, dict):
            raise PrometheusError("Invalid metric labels")

        target_id = labels.get("target_id")

        if not isinstance(target_id, str) or not target_id:
            raise PrometheusError("Missing target_id label")

        if target_id in parsed:
            raise PrometheusError(
                f"Duplicate series for target: {target_id}"
            )

        values = series.get("values")

        if not isinstance(values, list):
            raise PrometheusError("Invalid sample list")

        samples = {}

        for sample in values:

            if not isinstance(sample, list) or len(sample) != 2:
                raise PrometheusError("Invalid sample format")

            timestamp, raw_value = sample

            if (
                isinstance(timestamp, bool)
                or not isinstance(timestamp, (int, float))
                or not math.isfinite(timestamp)
                or timestamp % STEP_SECONDS != 0
            ):
                raise PrometheusError("Invalid sample timestamp")

            timestamp = int(timestamp)

            if timestamp in samples:
                raise PrometheusError("Duplicate timestamp")

            if not isinstance(raw_value, str):
                raise PrometheusError("Invalid sample value")

            try:
                value = float(raw_value)

            except ValueError as exc:
                raise PrometheusError(
                    f"Invalid numeric value: {raw_value}"
                ) from exc

            # Missing or non-finite values must never become zero.
            samples[timestamp] = (
                value if math.isfinite(value) else None
            )

        parsed[target_id] = samples

    return parsed
