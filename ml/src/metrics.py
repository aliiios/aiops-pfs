import time
from collections.abc import Callable
from contextlib import contextmanager
from threading import Lock

from prometheus_client import (
    CollectorRegistry,
    Counter,
    Gauge,
    start_http_server,
)

from ml.src.service import TickReport


class WorkerMetrics:
    """Prometheus metrics for the ML inference worker."""

    def __init__(
        self,
        clock: Callable[[], float] = time.time,
    ):
        self.registry = CollectorRegistry()
        self._clock = clock
        self._lock = Lock()
        self._latest_window = None

        self.ticks = Counter(
            "aiops_ml_ticks_total",
            "Number of worker ticks",
            registry=self.registry,
        )

        self.failures = Counter(
            "aiops_ml_failed_ticks_total",
            "Ticks interrupted by a database failure",
            registry=self.registry,
        )

        self.windows = Counter(
            "aiops_ml_windows_processed_total",
            "Successfully committed window processing attempts",
            registry=self.registry,
        )

        self.generated = Counter(
            "aiops_ml_results_generated_total",
            "Generated results including replays",
            registry=self.registry,
        )

        self.written = Counter(
            "aiops_ml_results_written_total",
            "Inserted or updated database results",
            registry=self.registry,
        )

        self.last_window = Gauge(
            "aiops_ml_last_processed_window_timestamp_seconds",
            "Unix timestamp of the newest committed window",
            registry=self.registry,
        )

        self.unknown = Gauge(
            "aiops_ml_latest_unknown_results",
            "Unknown generated results in the newest window",
            registry=self.registry,
        )

        self.missing = Gauge(
            "aiops_ml_latest_missing_windows",
            "Missing target windows in the newest processed minute",
            registry=self.registry,
        )

        self.freshness = Gauge(
            "aiops_ml_freshness_seconds",
            "Age of the newest committed window",
            registry=self.registry,
        )

        self.freshness.set_function(self.freshness_seconds)

    def freshness_seconds(self) -> float:
        with self._lock:
            if self._latest_window is None:
                return float("nan")

            return max(
                0.0,
                self._clock() - self._latest_window,
            )

    def record_tick(self, report: TickReport) -> None:
        self.ticks.inc()

        if report.failure_type is not None:
            self.failures.inc()

        for stats in report.completed:
            self.windows.inc()
            self.generated.inc(stats.generated_results)
            self.written.inc(stats.written_results)

        if not report.completed:
            return

        latest = max(
            report.completed,
            key=lambda stats: stats.window_end,
        )

        timestamp = latest.window_end.timestamp()

        with self._lock:
            if self._latest_window is None or timestamp >= self._latest_window:
                self._latest_window = timestamp

                self.last_window.set(timestamp)
                self.unknown.set(latest.unknown_results)
                self.missing.set(latest.missing_windows)


@contextmanager
def serve_metrics(
    metrics: WorkerMetrics,
    host: str,
    port: int,
):
    """Expose Prometheus metrics and close the server on exit."""
    server, thread = start_http_server(
        port,
        addr=host,
        registry=metrics.registry,
    )

    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
