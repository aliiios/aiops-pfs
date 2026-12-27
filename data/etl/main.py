
"""Command-line entry point for the AIOps ETL service."""

import argparse
import json
import logging
import os
import signal
import time

from dataclasses import asdict
from datetime import datetime, timezone
from threading import Event
from time import time as wall_time

import psycopg

from data.etl.catalog import load_catalog
from data.etl.pipeline import (
    run_once,
    BatchResult,
    DEFAULT_BOOTSTRAP_WINDOWS,
    DEFAULT_MAX_BATCH_WINDOWS,
)
from data.etl.prometheus_client import (
    PrometheusClient,
    PrometheusError,
)
from data.etl.repository import FeatureRepository
from data.etl.observability import ETLStatus, start_metrics_server
from data.etl.scheduler import delay_after_cycle


logger = logging.getLogger(__name__)


def positive_int(value: str) -> int:
    number = int(value)

    if number < 1:
        raise argparse.ArgumentTypeError(
            "Value must be positive"
        )

    return number


def valid_port(value: str) -> int:
    number = int(value)
    if not 0 <= number <= 65535:
        raise argparse.ArgumentTypeError("Port must be between 0 and 65535")
    return number


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="AIOps incremental ETL service"
    )

    parser.add_argument(
        "--once",
        action="store_true",
        help="Execute one ETL cycle and exit",
    )

    parser.add_argument(
        "--interval",
        type=positive_int,
        default=60,
        help="Polling interval in seconds (default: 60)",
    )

    parser.add_argument(
        "--align-second",
        type=int,
        choices=range(15, 60),
        default=None,
        metavar="15-59",
        help="Align ETL cycles to a UTC second",
    )

    parser.add_argument(
        "--prometheus-url",
        default=os.getenv(
            "PROMETHEUS_URL",
            "http://127.0.0.1:9090",
        ),
    )

    parser.add_argument(
        "--bootstrap-windows",
        type=int,
        choices=range(1, 61),
        default=DEFAULT_BOOTSTRAP_WINDOWS,
        metavar="1-60",
    )

    parser.add_argument(
        "--max-batch-windows",
        type=int,
        choices=range(1, 61),
        default=DEFAULT_MAX_BATCH_WINDOWS,
        metavar="1-60",
    )

    parser.add_argument(
        "--metrics-host",
        default=os.getenv("ETL_METRICS_HOST", "0.0.0.0"),
        help="Bind address for /health and /metrics",
    )

    parser.add_argument(
        "--metrics-port",
        type=valid_port,
        default=int(os.getenv("ETL_METRICS_PORT", "9108")),
        help="HTTP port for /health and /metrics",
    )

    parser.add_argument(
        "--stale-after-seconds",
        type=positive_int,
        default=int(os.getenv("ETL_STALE_AFTER_SECONDS", "120")),
        help="Health becomes stale after this cursor/cycle age",
    )

    args = parser.parse_args(argv)

    if args.align_second is not None and args.interval != 60:
        parser.error(
            "--align-second requires --interval 60"
        )

    return args


def run_cycle(
    client,
    catalog,
    *,
    bootstrap_windows: int,
    max_batch_windows: int,
) -> BatchResult:
    """Open a database connection and execute one batch."""

    with psycopg.connect(
        autocommit=True,
        connect_timeout=5,
        options="-c timezone=UTC",
    ) as connection:

        repository = FeatureRepository(connection)

        return run_once(
            client,
            catalog,
            repository,
            bootstrap_windows=bootstrap_windows,
            max_batch_windows=max_batch_windows,
        )


def log_result(result: BatchResult) -> None:
    """Log batch statistics with UTC timestamps."""

    payload = asdict(result)

    timestamp_fields = (
        "checkpoint_before",
        "checkpoint_after",
        "start",
        "end",
        "latest_closed",
    )

    for field in timestamp_fields:
        value = payload[field]

        if value is not None:
            payload[field] = datetime.fromtimestamp(
                value, tz=timezone.utc
            ).isoformat()

    if result.extracted_rows == 0:
        event = "no_new_windows"
    else:
        event = "batch_committed"

    payload["event"] = event

    logger.info(json.dumps(payload, sort_keys=True))


def main(argv=None, *, stop_event=None) -> int:
    args = parse_args(argv)

    stop = stop_event if stop_event is not None else Event()
    status = ETLStatus(stale_after_s=args.stale_after_seconds)
    http_server = None

    try:
        catalog = load_catalog()

        client = PrometheusClient(
            args.prometheus_url
        )

        if not args.once:
            http_server = start_metrics_server(
                status,
                args.metrics_host,
                args.metrics_port,
            )

        logger.info(json.dumps({
            "event": "etl_started",
            "mode": "once" if args.once else "continuous",
            "interval_seconds": args.interval,
            "bootstrap_windows": args.bootstrap_windows,
            "max_batch_windows": args.max_batch_windows,
            "metrics_port": args.metrics_port if not args.once else None,
        }, sort_keys=True))

        while not stop.is_set():
            cycle_started_at = wall_time()

            try:
                result = run_cycle(
                    client,
                    catalog,
                    bootstrap_windows=args.bootstrap_windows,
                    max_batch_windows=args.max_batch_windows,
                )

                cycle_finished_at = wall_time()
                cycle_duration = max(0.0, cycle_finished_at - cycle_started_at)
                status.record_success(result, cycle_duration)
                log_result(result)

            except Exception as exc:
                cycle_finished_at = wall_time()
                cycle_duration = max(0.0, cycle_finished_at - cycle_started_at)
                if isinstance(exc, PrometheusError):
                    component = "prometheus"
                elif isinstance(exc, psycopg.Error):
                    component = "postgres"
                else:
                    component = "etl"
                status.record_failure(component, cycle_duration)
                logger.error(json.dumps({
                    "event": "etl_cycle_failed",
                    "component": component,
                    "error_type": type(exc).__name__,
                }, sort_keys=True))

                if args.once:
                    return 1

                delay = delay_after_cycle(
                    started_at=cycle_started_at,
                    finished_at=cycle_finished_at,
                    interval_s=args.interval,
                    align_second=args.align_second,
                )

                stop.wait(max(1.0, delay))
                continue

            if args.once:
                return 0

            # Catch up faster when historical windows remain.
            delay = delay_after_cycle(
                started_at=cycle_started_at,
                finished_at=cycle_finished_at,
                interval_s=args.interval,
                align_second=args.align_second,
                backlog=result.remaining_windows > 0,
            )

            logger.debug(json.dumps({
                "event": "etl_cycle_scheduled",
                "delay_seconds": round(delay, 3),
            }, sort_keys=True))

            stop.wait(delay)

    except KeyboardInterrupt:
        logger.info(json.dumps({"event": "etl_interrupt_received"}))

    except Exception as exc:
        logger.error(json.dumps({
            "event": "etl_fatal_error",
            "error_type": type(exc).__name__,
        }, sort_keys=True))
        return 1

    finally:
        if http_server is not None:
            http_server.shutdown()
            http_server.server_close()
        logger.info(json.dumps({"event": "etl_stopped"}))

    return 0


def configure_logging():
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%SZ",
    )

    formatter.converter = time.gmtime

    handler = logging.StreamHandler()
    handler.setFormatter(formatter)

    logging.basicConfig(
        level=logging.INFO,
        handlers=[handler],
    )


if __name__ == "__main__":
    configure_logging()

    stop_event = Event()

    signal.signal(
        signal.SIGTERM,
        lambda signum, frame: stop_event.set(),
    )

    raise SystemExit(
        main(stop_event=stop_event)
    )
