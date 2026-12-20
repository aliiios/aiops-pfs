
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
from data.etl.scheduler import delay_after_cycle


logger = logging.getLogger(__name__)


def positive_int(value: str) -> int:
    number = int(value)

    if number < 1:
        raise argparse.ArgumentTypeError(
            "Value must be positive"
        )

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

    try:
        catalog = load_catalog()

        client = PrometheusClient(
            args.prometheus_url
        )

        logger.info(
            "ETL started: mode=%s interval=%ss "
            "bootstrap=%s max_batch=%s",
            "once" if args.once else "continuous",
            args.interval,
            args.bootstrap_windows,
            args.max_batch_windows,
        )

        while not stop.is_set():
            cycle_started_at = wall_time()

            try:
                result = run_cycle(
                    client,
                    catalog,
                    bootstrap_windows=args.bootstrap_windows,
                    max_batch_windows=args.max_batch_windows,
                )

                log_result(result)

            except (
                PrometheusError,
                psycopg.OperationalError,
            ) as exc:

                logger.error(
                    "ETL cycle failed: %s: %s",
                    type(exc).__name__,
                    exc,
                )

                if args.once:
                    return 1

                delay = delay_after_cycle(
                    started_at=cycle_started_at,
                    finished_at=wall_time(),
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
                finished_at=wall_time(),
                interval_s=args.interval,
                align_second=args.align_second,
                backlog=result.remaining_windows > 0,
            )

            logger.debug(
                "Next ETL cycle in %.2f seconds",
                delay,
            )

            stop.wait(delay)

    except KeyboardInterrupt:
        logger.info("Keyboard interrupt received")

    except Exception:
        logger.exception("Fatal ETL error")
        return 1

    finally:
        logger.info("ETL stopped")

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
