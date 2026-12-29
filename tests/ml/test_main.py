from datetime import UTC, datetime
from unittest.mock import MagicMock

import psycopg
import pytest

from ml.src.main import (
    CONFIG_DIR,
    build_runtime_engine,
    main,
    parse_window_end,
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


@pytest.fixture
def runtime(monkeypatch):
    monkeypatch.setenv("AIOPS_ML_DSN", "dbname=aiops")

    monkeypatch.setattr(
        "ml.src.main.utc_now",
        lambda: NOW,
    )

    monkeypatch.setattr(
        "ml.src.main.install_shutdown_handlers",
        MagicMock(),
    )

    monkeypatch.setattr(
        "ml.src.main.serve_metrics",
        MagicMock(),
    )

    processor = MagicMock(side_effect=lambda dsn, engine, end: make_stats(end))

    monkeypatch.setattr(
        "ml.src.main.process_postgres_window",
        processor,
    )

    return processor


def test_provisional_engine():
    engine = build_runtime_engine(CONFIG_DIR)

    assert not engine.mad_models
    assert not engine.if_models

    assert engine.baseline_config.version == "baseline-dev-v1"
    assert engine.forecast_model_version == "forecast-dev-v1"
    assert engine.forecast_config.horizon_s == 300


def test_requires_explicit_provisional_mode(runtime):
    with pytest.raises(SystemExit) as exc:
        main(["--once"])

    assert exc.value.code == 2
    runtime.assert_not_called()


def test_missing_dsn(runtime, monkeypatch):
    monkeypatch.delenv("AIOPS_ML_DSN")

    with pytest.raises(SystemExit) as exc:
        main(["--provisional", "--once"])

    assert exc.value.code == 2
    runtime.assert_not_called()


def test_once(runtime):
    assert (
        main(
            [
                "--provisional",
                "--once",
                "--replay-minutes",
                "1",
            ]
        )
        == 0
    )

    runtime.assert_called_once()

    assert runtime.call_args.args[2] == LATEST


def test_manual_replay(runtime):
    assert (
        main(
            [
                "--provisional",
                "--window-end",
                "2026-12-19T17:55:00Z",
            ]
        )
        == 0
    )

    runtime.assert_called_once()

    assert runtime.call_args.args[2] == datetime(2026, 12, 19, 17, 55, tzinfo=UTC)


def test_future_window_rejected(runtime):
    with pytest.raises(SystemExit) as exc:
        main(
            [
                "--provisional",
                "--window-end",
                "2026-12-19T18:01:00Z",
            ]
        )

    assert exc.value.code == 2
    runtime.assert_not_called()


def test_database_failure_exit_code(runtime):
    runtime.side_effect = psycopg.OperationalError("Connection failed")

    assert (
        main(
            [
                "--provisional",
                "--once",
            ]
        )
        == 1
    )


def test_continuous_mode(runtime, monkeypatch):
    service = MagicMock()

    monkeypatch.setattr(
        "ml.src.main.run_forever",
        service,
    )

    assert main(["--provisional"]) == 0

    service.assert_called_once()
    runtime.assert_not_called()


def test_utc_window_parsing():
    assert parse_window_end("2026-12-19T18:00:00Z") == LATEST


@pytest.mark.parametrize(
    "value",
    [
        "invalid",
        "2026-12-19T18:00:00",
        "2026-12-19T18:00:15Z",
        "2026-12-19T18:00:00+01:00",
    ],
)
def test_invalid_window_parsing(value):
    import argparse

    with pytest.raises(argparse.ArgumentTypeError):
        parse_window_end(value)


def test_registry_mode(runtime, monkeypatch, tmp_path):
    from ml.src.model_registry import ModelRegistry

    registry_path = tmp_path / "registry.json"

    models = ModelRegistry(
        mad_models={("s3.host", "cpu_pct"): MagicMock()},
        if_models={
            "host": MagicMock(),
            "lab_api": MagicMock(),
        },
    )

    loader = MagicMock(return_value=models)

    monkeypatch.setattr(
        "ml.src.main.load_model_registry",
        loader,
    )

    assert (
        main(
            [
                "--model-registry",
                str(registry_path),
                "--once",
                "--replay-minutes",
                "1",
            ]
        )
        == 0
    )

    loader.assert_called_once_with(registry_path)
    runtime.assert_called_once()

    engine = runtime.call_args.args[1]

    assert engine.mad_models == models.mad_models
    assert engine.if_models == models.if_models


def test_runtime_modes_mutually_exclusive(runtime):
    with pytest.raises(SystemExit) as exc:
        main(
            [
                "--provisional",
                "--model-registry",
                "registry.json",
                "--once",
            ]
        )

    assert exc.value.code == 2
    runtime.assert_not_called()


def test_missing_registry_fails_closed(runtime, tmp_path):
    with pytest.raises(SystemExit) as exc:
        main(
            [
                "--model-registry",
                str(tmp_path / "missing.json"),
                "--once",
            ]
        )

    assert exc.value.code == 2
    runtime.assert_not_called()


def test_invalid_registry_fails_closed(runtime, tmp_path):
    path = tmp_path / "registry.json"
    path.write_text("{}")

    with pytest.raises(SystemExit) as exc:
        main(
            [
                "--model-registry",
                str(path),
                "--once",
            ]
        )

    assert exc.value.code == 2
    runtime.assert_not_called()
