import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ml.src.config import load_baseline_config
from ml.src.engine import InferenceEngine
from ml.src.forecasting import load_forecast_config
from ml.src.worker import run_window

ROOT = Path(__file__).resolve().parents[2]

NOW = datetime(2026, 12, 19, 18, 0, tzinfo=UTC)


def host_row():
    return json.loads((ROOT / "contracts/fixtures/sql/feature_host.json").read_text())


def make_history():
    history = []

    for offset in range(5, 0, -1):
        row = deepcopy(host_row())

        row["window_end"] = NOW - timedelta(minutes=offset)
        row["ingested_at"] = row["window_end"] + timedelta(seconds=20)

        history.append(row)

    return history


@pytest.fixture
def engine():
    return InferenceEngine(
        baseline_config=load_baseline_config(ROOT / "ml/configs/baselines.json"),
        forecast_config=load_forecast_config(ROOT / "ml/configs/forecast.json"),
        forecast_model_version="forecast-dev-v1",
        mad_models={},
        if_models={},
    )


@pytest.fixture
def repository():
    repo = MagicMock()

    repo.fetch_enabled_targets.return_value = ["s3.host"]
    repo.fetch_windows.return_value = [host_row()]
    repo.fetch_history.return_value = make_history()
    repo.upsert_results.side_effect = len

    return repo


def test_complete_cycle(repository, engine):
    stats = run_window(repository, engine, NOW)

    assert stats.targets == 1
    assert stats.generated_results == 4
    assert stats.written_results == 4
    assert stats.unknown_results == 0

    repository.connection.transaction.assert_called_once()

    repository.fetch_history.assert_called_once_with(
        "s3.host",
        NOW,
        previous_samples=5,
    )


def test_missing_target(repository, engine):
    repository.fetch_windows.return_value = []

    stats = run_window(repository, engine, NOW)

    assert stats.missing_windows == 1
    assert stats.generated_results == 4
    assert stats.unknown_results == 4

    results = repository.upsert_results.call_args.args[0]

    assert all(r["quality"] == "missing" for r in results)
    assert all(r["is_anomaly"] is None for r in results)
    assert all(r["breach_predicted"] is None for r in results)

    repository.fetch_history.assert_not_called()


def test_invalid_current_window(repository, engine):
    row = host_row()
    row["cpu_pct"] = 150.0

    repository.fetch_windows.return_value = [row]

    stats = run_window(repository, engine, NOW)

    assert stats.invalid_windows == 1
    assert stats.unknown_results == 4

    results = repository.upsert_results.call_args.args[0]

    assert all(r["quality"] == "missing" for r in results)


def test_invalid_historical_window(repository, engine):
    history = make_history()
    history[0]["disk_pct"] = 150.0

    repository.fetch_history.return_value = history

    stats = run_window(repository, engine, NOW)

    assert stats.invalid_history == 1
    assert stats.generated_results == 4
    assert stats.unknown_results == 2

    results = repository.upsert_results.call_args.args[0]

    for result in results:
        if result["kind"] == "forecast":
            assert result["quality"] == "partial"
        else:
            assert result["quality"] == "valid"


def test_database_failure_propagates(repository, engine):
    repository.upsert_results.side_effect = RuntimeError("Database unavailable")

    with pytest.raises(RuntimeError, match="Database unavailable"):
        run_window(repository, engine, NOW)

    transaction = repository.connection.transaction.return_value

    assert transaction.__exit__.call_args.args[0] is RuntimeError
