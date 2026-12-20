from datetime import UTC, datetime, timedelta, timezone

import pytest

from ml.src.scheduler import (
    ScheduleConfig,
    latest_eligible_window,
    next_tick_at,
    scheduled_windows,
)

NOW = datetime(2026, 12, 19, 18, 0, tzinfo=UTC)

CONFIG = ScheduleConfig()


@pytest.mark.parametrize(
    ("seconds", "expected_offset"),
    [
        (29, -1),
        (30, 0),
        (59, 0),
    ],
)
def test_eligibility_boundary(seconds, expected_offset):
    now = NOW + timedelta(seconds=seconds)

    assert latest_eligible_window(now, CONFIG) == (
        NOW + timedelta(minutes=expected_offset)
    )


def test_bounded_replay():
    now = NOW + timedelta(seconds=30)

    windows = scheduled_windows(now, CONFIG)

    assert windows == tuple(NOW - timedelta(minutes=offset) for offset in range(5))


def test_next_tick():
    now = NOW + timedelta(seconds=35)

    assert next_tick_at(now, CONFIG) == (NOW + timedelta(minutes=1, seconds=30))


def test_restart_after_interruption():
    resumed = NOW + timedelta(
        minutes=10,
        seconds=35,
    )

    windows = scheduled_windows(resumed, CONFIG)

    assert len(windows) == 5
    assert windows[0] == NOW + timedelta(minutes=10)
    assert windows[-1] == NOW + timedelta(minutes=6)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"delay_s": -1},
        {"delay_s": 60},
        {"delay_s": True},
        {"replay_minutes": 0},
        {"replay_minutes": 61},
        {"replay_minutes": True},
    ],
)
def test_invalid_configuration(kwargs):
    with pytest.raises((TypeError, ValueError)):
        ScheduleConfig(**kwargs)


@pytest.mark.parametrize(
    "invalid_time",
    [
        NOW.replace(tzinfo=None),
        NOW.astimezone(timezone(timedelta(hours=1))),
    ],
)
def test_non_utc_time_rejected(invalid_time):
    with pytest.raises(ValueError):
        latest_eligible_window(invalid_time, CONFIG)
