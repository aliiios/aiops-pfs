from dataclasses import dataclass
from datetime import UTC, datetime, timedelta


@dataclass(frozen=True)
class ScheduleConfig:
    delay_s: int = 30
    replay_minutes: int = 5

    def __post_init__(self):
        if type(self.delay_s) is not int:
            raise TypeError("Delay must be an integer")

        if not 0 <= self.delay_s < 60:
            raise ValueError("Delay must be between 0 and 59")

        if type(self.replay_minutes) is not int:
            raise TypeError("Replay size must be an integer")

        if not 1 <= self.replay_minutes <= 60:
            raise ValueError("Replay size must be between 1 and 60")


def latest_eligible_window(
    now: datetime,
    config: ScheduleConfig,
) -> datetime:
    """Return the latest minute eligible for inference."""
    if not isinstance(now, datetime):
        raise TypeError("Current time must be a datetime")

    if now.utcoffset() != timedelta(0):
        raise ValueError("Current time must be UTC")

    return (now.astimezone(UTC) - timedelta(seconds=config.delay_s)).replace(
        second=0, microsecond=0
    )


def scheduled_windows(
    now: datetime,
    config: ScheduleConfig,
) -> tuple[datetime, ...]:
    """Process the newest window first, then recent windows."""
    latest = latest_eligible_window(now, config)

    return tuple(
        latest - timedelta(minutes=offset) for offset in range(config.replay_minutes)
    )


def next_tick_at(
    now: datetime,
    config: ScheduleConfig,
) -> datetime:
    """Return the next UTC-aligned inference execution time."""
    latest = latest_eligible_window(now, config)

    return latest + timedelta(
        minutes=1,
        seconds=config.delay_s,
    )
