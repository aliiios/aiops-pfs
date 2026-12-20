"""Prometheus query_range client for AIOps M2."""
import json
import time

from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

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
class PrometheusClient:
    """HTTP client for Prometheus range queries."""

    RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}

    def __init__(
        self,
        base_url: str,
        timeout_s: float = 10.0,
        max_attempts: int = 3,
        backoff_s: float = 1.0,
    ):
        url = urlsplit(base_url)

        if (
            url.scheme not in {"http", "https"}
            or not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
        ):
            raise ValueError("Invalid Prometheus base URL")

        if not math.isfinite(timeout_s) or timeout_s <= 0:
            raise ValueError("Timeout must be positive")

        if type(max_attempts) is not int or not 1 <= max_attempts <= 5:
            raise ValueError("Maximum attempts must be between 1 and 5")

        if not math.isfinite(backoff_s) or backoff_s < 0:
            raise ValueError("Backoff must be non-negative")

        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s
        self.max_attempts = max_attempts
        self.backoff_s = backoff_s

    def query_range(
        self,
        query: str,
        start: int,
        end: int,
    ) -> dict[str, dict[int, float | None]]:
        """Execute a Prometheus range query."""

        if not isinstance(query, str) or not query.strip():
            raise ValueError("Prometheus query cannot be empty")

        if type(start) is not int or type(end) is not int:
            raise ValueError("Timestamps must be integers")

        if start > end:
            raise ValueError("Start must not exceed end")

        if start % STEP_SECONDS or end % STEP_SECONDS:
            raise ValueError("Timestamps must be minute-aligned")

        if end > last_closed_window():
            raise ValueError("End exceeds the latest closed window")

        params = urlencode({
            "query": query,
            "start": start,
            "end": end,
            "step": STEP_SECONDS,
            "timeout": "5s",
        })

        url = (
            f"{self.base_url}/api/v1/query_range"
            f"?{params}"
        )

        request = Request(
            url,
            headers={"Accept": "application/json"},
            method="GET",
        )

        for attempt in range(1, self.max_attempts + 1):

            try:
                with urlopen(
                    request,
                    timeout=self.timeout_s,
                ) as response:
                    body = response.read()

            except HTTPError as exc:

                status = exc.code
                exc.close()

                if (
                    status not in self.RETRYABLE_STATUS_CODES
                    or attempt == self.max_attempts
                ):
                    raise PrometheusError(
                        f"Prometheus HTTP {status} "
                        f"after {attempt} attempt(s)"
                    ) from exc

            except (URLError, OSError, HTTPException) as exc:

                if attempt == self.max_attempts:
                    raise PrometheusError(
                        f"Prometheus network error "
                        f"after {attempt} attempt(s)"
                    ) from exc

            else:

                try:
                    payload = json.loads(body)

                except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                    raise PrometheusError(
                        "Invalid Prometheus JSON response"
                    ) from exc

                result = parse_matrix(payload)

                for samples in result.values():
                    for timestamp in samples:
                        if not start <= timestamp <= end:
                            raise PrometheusError(
                                "Sample outside requested time range"
                            )

                return result

            delay = min(
                self.backoff_s * 2 ** (attempt - 1),
                5.0,
            )

            time.sleep(delay)

        raise PrometheusError("Prometheus query failed")
