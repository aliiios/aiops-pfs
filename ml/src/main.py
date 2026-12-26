import argparse
import json
import logging
import os
import signal
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from threading import Event

from ml.src.config import load_baseline_config
from ml.src.engine import InferenceEngine
from ml.src.forecasting import load_forecast_config
from ml.src.metrics import WorkerMetrics, serve_metrics
from ml.src.model_registry import ModelRegistry, load_model_registry
from ml.src.scheduler import (
    ScheduleConfig,
    latest_eligible_window,
)
from ml.src.service import (
    process_postgres_window,
    run_forever,
    run_tick,
    utc_now,
)

LOGGER = logging.getLogger(__name__)

CONFIG_DIR = Path(__file__).resolve().parents[1] / "configs"


def build_runtime_engine(
    config_dir: Path,
    *,
    model_registry: Path | None = None,
) -> InferenceEngine:
    """Load explicitly selected inference models."""
    registry = (
        load_model_registry(model_registry)
        if model_registry is not None
        else ModelRegistry({}, {})
    )
    forecast_path = config_dir / "forecast.json"

    forecast_raw = json.loads(forecast_path.read_text(encoding="utf-8"))

    return InferenceEngine(
        baseline_config=load_baseline_config(config_dir / "baselines.json"),
        forecast_config=load_forecast_config(forecast_path),
        forecast_model_version=forecast_raw["version"],
        mad_models=registry.mad_models,
        if_models=registry.if_models,
    )


def install_shutdown_handlers(stop: Event) -> None:
    """Request graceful shutdown on SIGINT or SIGTERM."""

    def shutdown(_signum, _frame):
        stop.set()

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)


def parse_window_end(value: str) -> datetime:
    """Parse a UTC-aligned historical window."""
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Invalid ISO timestamp") from exc

    if timestamp.utcoffset() != timedelta(0):
        raise argparse.ArgumentTypeError("Timestamp must be UTC")

    if timestamp.second or timestamp.microsecond:
        raise argparse.ArgumentTypeError("Timestamp must be minute aligned")

    return timestamp.astimezone(UTC)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AIOps ML inference worker")

    runtime_mode = parser.add_mutually_exclusive_group(required=True)

    runtime_mode.add_argument(
        "--provisional",
        action="store_true",
        help="Enable provisional static and forecast methods",
    )

    runtime_mode.add_argument(
        "--model-registry",
        type=Path,
        help="Load validated, versioned MAD and Isolation Forest models",
    )

    mode = parser.add_mutually_exclusive_group()

    mode.add_argument(
        "--once",
        action="store_true",
        help="Execute one scheduled cycle",
    )

    mode.add_argument(
        "--window-end",
        type=parse_window_end,
        help="Replay a specific UTC minute",
    )

    parser.add_argument(
        "--config-dir",
        type=Path,
        default=CONFIG_DIR,
    )

    parser.add_argument(
        "--delay-s",
        type=int,
        default=30,
    )

    parser.add_argument(
        "--replay-minutes",
        type=int,
        default=5,
    )

    parser.add_argument(
        "--metrics-host",
        default="127.0.0.1",
    )

    parser.add_argument(
        "--metrics-port",
        type=int,
        default=9108,
    )

    args = parser.parse_args(argv)

    if not 1 <= args.metrics_port <= 65535:
        parser.error("Invalid metrics port")

    dsn = os.environ.get("AIOPS_ML_DSN", "").strip()

    if not dsn:
        parser.error("AIOPS_ML_DSN is required")

    try:
        config = ScheduleConfig(
            delay_s=args.delay_s,
            replay_minutes=args.replay_minutes,
        )

        engine = build_runtime_engine(
            args.config_dir,
            model_registry=args.model_registry,
        )

    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.error(f"Invalid ML configuration: {exc}")

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    if args.provisional:
        LOGGER.warning(
            "Provisional mode: MAD and Isolation Forest disabled pending trained models"
        )
    else:
        LOGGER.info(
            "Registry mode: %s MAD models, %s Isolation Forest models",
            len(engine.mad_models),
            len(engine.if_models),
        )

    stop = Event()
    install_shutdown_handlers(stop)

    process = partial(
        process_postgres_window,
        dsn,
        engine,
    )

    now = utc_now()

    if args.window_end is not None:
        if args.window_end > latest_eligible_window(now, config):
            parser.error("Window is not yet eligible")

        replay_config = ScheduleConfig(
            delay_s=config.delay_s,
            replay_minutes=1,
        )

        report = run_tick(
            process,
            replay_config,
            args.window_end + timedelta(seconds=config.delay_s),
            stop,
        )

        return int(report.failure_type is not None)

    if args.once:
        report = run_tick(
            process,
            config,
            now,
            stop,
        )

        return int(report.failure_type is not None)

    metrics = WorkerMetrics()

    with serve_metrics(
        metrics,
        args.metrics_host,
        args.metrics_port,
    ):
        run_forever(
            process,
            config,
            stop,
            on_tick=metrics.record_tick,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
