from datetime import UTC, datetime, timedelta
from threading import Event
from unittest.mock import MagicMock, patch

import psycopg
import pytest

from ml.src.scheduler import ScheduleConfig
from ml.src.service import (
    process_postgres_window,
    run_forever,
    run_tick,
)
from ml.src.worker import CycleStats

NOW = datetime(2026, 12, 19, 18, 0, 30, tzinfo=UTC)

LATEST = NOW.replace(second=0)


def make_stats(window_end):
    return CycleStats(
        window_end=window_end,
        targets=4,
        missing_windows=0,
        invalid_windows=0,
        invalid_history=0,
        unsupported_targets=0,
        generated_results=13,
        unknown_results=0,
        written_results=13,
    )


def test_postgres_connection():
    engine = MagicMock()

    with (
        patch("ml.src.service.psycopg.connect") as connect,
        patch("ml.src.service.run_window") as worker,
    ):
        connection = connect.return_value.__enter__.return_value
        worker.return_value = make_stats(LATEST)

        result = process_postgres_window(
            "dbname=aiops",
            engine,
            LATEST,
        )

        assert result == make_stats(LATEST)

        repository, used_engine, window = worker.call_args.args

        assert repository.connection is connection
        assert used_engine is engine
        assert window == LATEST

        assert connect.call_args.kwargs["connect_timeout"] == 5

        connect.return_value.__exit__.assert_called_once()


def test_tick_processes_newest_first():
    processor = MagicMock(side_effect=make_stats)

    report = run_tick(
        processor,
        ScheduleConfig(replay_minutes=3),
        NOW,
        Event(),
    )

    assert report.failure_type is None

    assert [item.window_end for item in report.completed] == [
        LATEST,
        LATEST - timedelta(minutes=1),
        LATEST - timedelta(minutes=2),
    ]


def test_transient_database_failure(caplog):
    processor = MagicMock(
        side_effect=psycopg.OperationalError("Sensitive connection detail")
    )

    report = run_tick(
        processor,
        ScheduleConfig(),
        NOW,
        Event(),
    )

    assert report.completed == ()
    assert report.failure_type == "OperationalError"
    assert processor.call_count == 1

    assert "Sensitive connection detail" not in caplog.text


def test_unexpected_error_not_hidden():
    processor = MagicMock(side_effect=ValueError("Invalid configuration"))

    with pytest.raises(ValueError, match="Invalid configuration"):
        run_tick(
            processor,
            ScheduleConfig(),
            NOW,
            Event(),
        )


def test_stop_prevents_processing():
    processor = MagicMock()
    stop = Event()
    stop.set()

    report = run_tick(
        processor,
        ScheduleConfig(),
        NOW,
        stop,
    )

    assert report.completed == ()
    processor.assert_not_called()


def test_aligned_execution(monkeypatch):
    processor = MagicMock(side_effect=make_stats)
    observer = MagicMock()
    stop = Event()

    clock = MagicMock(
        side_effect=[
            NOW,
            NOW + timedelta(seconds=5),
        ]
    )

    def wait(timeout):
        assert timeout == 55.0
        stop.set()

    monkeypatch.setattr(stop, "wait", wait)

    run_forever(
        processor,
        ScheduleConfig(replay_minutes=1),
        stop,
        clock=clock,
        on_tick=observer,
    )

    processor.assert_called_once_with(LATEST)
    observer.assert_called_once()


def test_overrun_processes_next_window(monkeypatch):
    processor = MagicMock(side_effect=make_stats)
    stop = Event()

    resumed = NOW + timedelta(seconds=61)

    clock = MagicMock(
        side_effect=[
            NOW,
            resumed,
            resumed,
        ]
    )

    wait = MagicMock()
    monkeypatch.setattr(stop, "wait", wait)

    reports = []

    def observe(report):
        reports.append(report)

        if len(reports) == 2:
            stop.set()

    run_forever(
        processor,
        ScheduleConfig(replay_minutes=1),
        stop,
        clock=clock,
        on_tick=observe,
    )

    assert processor.call_count == 2

    assert processor.call_args_list[1].args == (LATEST + timedelta(minutes=1),)

    wait.assert_not_called()
