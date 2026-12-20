from datetime import UTC, datetime, timedelta
from math import isnan

from ml.src.metrics import WorkerMetrics
from ml.src.service import TickReport
from ml.src.worker import CycleStats

NOW = datetime(2026, 12, 19, 18, 0, tzinfo=UTC)


def make_stats(window=NOW, unknown=4, written=9):
    return CycleStats(
        window_end=window,
        targets=3,
        missing_windows=1,
        invalid_windows=0,
        invalid_history=0,
        unsupported_targets=0,
        generated_results=9,
        unknown_results=unknown,
        written_results=written,
    )


def test_initial_freshness_unknown():
    metrics = WorkerMetrics()

    assert isnan(metrics.freshness_seconds())


def test_successful_tick():
    metrics = WorkerMetrics(clock=lambda: NOW.timestamp() + 35)

    metrics.record_tick(TickReport(completed=(make_stats(),)))

    registry = metrics.registry

    assert registry.get_sample_value("aiops_ml_ticks_total") == 1

    assert registry.get_sample_value("aiops_ml_windows_processed_total") == 1

    assert registry.get_sample_value("aiops_ml_results_written_total") == 9

    assert registry.get_sample_value("aiops_ml_latest_unknown_results") == 4

    assert metrics.freshness_seconds() == 35


def test_replay_does_not_regress_freshness():
    metrics = WorkerMetrics(clock=lambda: NOW.timestamp() + 30)

    metrics.record_tick(
        TickReport(
            completed=(
                make_stats(),
                make_stats(
                    NOW - timedelta(minutes=1),
                    unknown=9,
                    written=0,
                ),
            )
        )
    )

    metrics.record_tick(
        TickReport(
            completed=(
                make_stats(
                    NOW - timedelta(minutes=2),
                    unknown=9,
                    written=0,
                ),
            )
        )
    )

    assert metrics.freshness_seconds() == 30

    assert metrics.registry.get_sample_value("aiops_ml_latest_unknown_results") == 4


def test_database_failure():
    metrics = WorkerMetrics()

    metrics.record_tick(
        TickReport(
            completed=(),
            failure_type="OperationalError",
        )
    )

    assert metrics.registry.get_sample_value("aiops_ml_failed_ticks_total") == 1

    assert isnan(metrics.freshness_seconds())
