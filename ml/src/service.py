import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import Event

import psycopg

from ml.src.engine import InferenceEngine
from ml.src.repository import PostgresRepository
from ml.src.scheduler import (
    ScheduleConfig,
    latest_eligible_window,
    next_tick_at,
    scheduled_windows,
)
from ml.src.worker import CycleStats, run_window

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class TickReport:
    completed: tuple[CycleStats, ...]
    failure_type: str | None = None


def utc_now() -> datetime:
    return datetime.now(UTC)


def process_postgres_window(
    dsn: str,
    engine: InferenceEngine,
    window_end: datetime,
) -> CycleStats:
    """Open a fresh database connection for one window."""
    with psycopg.connect(
        dsn,
        connect_timeout=5,
        options="-c timezone=UTC -c statement_timeout=5000",
    ) as connection:
        repository = PostgresRepository(connection)

        return run_window(
            repository,
            engine,
            window_end,
        )


def run_tick(
    process_window: Callable[[datetime], CycleStats],
    config: ScheduleConfig,
    now: datetime,
    stop: Event,
) -> TickReport:
    """Process the latest window and bounded replay."""
    completed = []

    for window_end in scheduled_windows(now, config):
        if stop.is_set():
            break

        try:
            stats = process_window(window_end)

        except (
            psycopg.OperationalError,
            psycopg.InterfaceError,
        ) as exc:
            LOGGER.warning(
                "Database failure at %s (%s)",
                window_end,
                type(exc).__name__,
            )

            return TickReport(
                completed=tuple(completed),
                failure_type=type(exc).__name__,
            )

        completed.append(stats)

        LOGGER.info(
            "Window=%s targets=%s generated=%s unknown=%s written=%s",
            stats.window_end,
            stats.targets,
            stats.generated_results,
            stats.unknown_results,
            stats.written_results,
        )

    return TickReport(completed=tuple(completed))


def run_forever(
    process_window: Callable[[datetime], CycleStats],
    config: ScheduleConfig,
    stop: Event,
    *,
    clock: Callable[[], datetime] = utc_now,
    on_tick: Callable[[TickReport], None] | None = None,
) -> None:
    """Run inference on UTC-aligned minute boundaries."""
    last_attempt = None

    while not stop.is_set():
        now = clock()
        eligible = latest_eligible_window(now, config)

        if last_attempt is None or eligible > last_attempt:
            last_attempt = eligible

            report = run_tick(
                process_window,
                config,
                now,
                stop,
            )

            if on_tick is not None:
                on_tick(report)

        if stop.is_set():
            break

        now = clock()

        if latest_eligible_window(now, config) > last_attempt:
            continue

        delay = (next_tick_at(now, config) - now).total_seconds()

        stop.wait(max(0.0, delay))
