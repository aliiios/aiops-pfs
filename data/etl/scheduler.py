
"""UTC-aligned scheduling for the ETL service."""

import math


WINDOW_SECONDS = 60
GRACE_SECONDS = 15


def next_tick_after(
    timestamp: float,
    align_second: int,
) -> float:
    """Return the next scheduled UTC tick."""

    if not GRACE_SECONDS <= align_second < WINDOW_SECONDS:
        raise ValueError("Invalid alignment second")

    minute = math.floor(
        (timestamp - align_second) / WINDOW_SECONDS
    ) + 1

    return minute * WINDOW_SECONDS + align_second


def delay_after_cycle(
    *,
    started_at: float,
    finished_at: float,
    interval_s: int,
    align_second: int | None = None,
    backlog: bool = False,
) -> float:
    """Calculate the delay before the next ETL cycle."""

    if backlog:
        return 1.0

    if align_second is None:
        return float(interval_s)

    next_tick = next_tick_after(
        started_at,
        align_second,
    )

    return max(0.0, next_tick - finished_at)
