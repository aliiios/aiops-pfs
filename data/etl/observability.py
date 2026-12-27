"""Thread-safe ETL health state and dependency-free Prometheus HTTP endpoint."""

from __future__ import annotations

import json
import threading

from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from time import time
from typing import Callable


@dataclass
class ETLStatus:
    """Runtime status for one ETL process, safe to read across threads."""

    stale_after_s: int = 120
    clock: Callable[[], float] = time
    started_at: float = field(init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)
    _values: dict = field(default_factory=dict, init=False)

    def __post_init__(self):
        if type(self.stale_after_s) is not int or self.stale_after_s < 1:
            raise ValueError("stale_after_s must be a positive integer")
        self.started_at = self.clock()
        self._values = {
            "last_cycle_success": None,
            "last_cycle_outcome": None,
            "last_ingestion_success": None,
            "last_cycle_duration": 0.0,
            "cycle_duration_sum": 0.0,
            "cycle_duration_count": 0,
            "cycles_total": {"success": 0, "error": 0},
            "rows_extracted_total": 0,
            "rows_inserted_total": 0,
            "rows_inserted_last_cycle": 0,
            "rows_updated_total": 0,
            "rows_affected_total": 0,
            "rows_affected_last_cycle": 0,
            "errors_total": {"postgres": 0, "prometheus": 0, "etl": 0},
            "postgres_up": None,
            "prometheus_up": None,
            "prometheus_last_observed": None,
            "checkpoint_timestamp": None,
            "latest_closed_timestamp": None,
            "last_error_component": None,
        }

    def record_success(self, result, duration_s: float) -> None:
        now = self.clock()
        with self._lock:
            values = self._values
            values["cycles_total"]["success"] += 1
            values["last_cycle_outcome"] = "success"
            values["last_cycle_success"] = now
            values["last_cycle_duration"] = max(0.0, duration_s)
            values["cycle_duration_sum"] += max(0.0, duration_s)
            values["cycle_duration_count"] += 1
            values["rows_extracted_total"] += result.extracted_rows
            inserted = getattr(result, "inserted_rows", 0)
            values["rows_inserted_total"] += inserted
            values["rows_inserted_last_cycle"] = inserted
            values["rows_updated_total"] += max(0, result.affected_rows - inserted)
            values["rows_affected_total"] += result.affected_rows
            values["rows_affected_last_cycle"] = result.affected_rows
            if result.checkpoint_after is not None:
                values["checkpoint_timestamp"] = float(result.checkpoint_after)
                values["latest_closed_timestamp"] = float(result.latest_closed)
                if (
                    result.extracted_rows > 0
                    or result.checkpoint_after != result.checkpoint_before
                ):
                    values["last_ingestion_success"] = now
            values["postgres_up"] = True
            if result.start is not None:
                values["prometheus_up"] = True
                values["prometheus_last_observed"] = now
            values["last_error_component"] = None

    def record_failure(self, component: str, duration_s: float) -> None:
        if component not in {"postgres", "prometheus", "etl"}:
            component = "etl"
        now = self.clock()
        with self._lock:
            values = self._values
            values["cycles_total"]["error"] += 1
            values["last_cycle_outcome"] = "error"
            values["last_cycle_duration"] = max(0.0, duration_s)
            values["cycle_duration_sum"] += max(0.0, duration_s)
            values["cycle_duration_count"] += 1
            values["errors_total"][component] += 1
            values["last_error_component"] = component
            if component == "postgres":
                values["postgres_up"] = False
            elif component == "prometheus":
                values["prometheus_up"] = False
                values["prometheus_last_observed"] = now
            # Unknown ETL errors do not assert that an external dependency is down.
            values["last_cycle_finished"] = now

    def snapshot(self) -> dict:
        now = self.clock()
        with self._lock:
            result = {
                key: (value.copy() if isinstance(value, dict) else value)
                for key, value in self._values.items()
            }
        checkpoint = result["checkpoint_timestamp"]
        latest = result["latest_closed_timestamp"]
        cycle_success = result["last_cycle_success"]
        result["cursor_age_s"] = None if checkpoint is None else max(0.0, now - checkpoint)
        result["ingestion_lag_s"] = (
            None if checkpoint is None or latest is None
            else max(0.0, latest - checkpoint)
        )
        result["stale"] = (
            cycle_success is None
            or now - cycle_success > self.stale_after_s
            or (result["cursor_age_s"] is not None and result["cursor_age_s"] > self.stale_after_s)
        )
        return result

    def health(self) -> tuple[int, dict]:
        state = self.snapshot()
        if state["last_cycle_outcome"] == "error":
            cycle_check = "error"
        elif state["stale"]:
            cycle_check = "stale"
        else:
            cycle_check = "fresh"
        checks = {
            "etl_cycle": cycle_check,
            "postgresql": _dependency_state(state["postgres_up"]),
            "prometheus": _dependency_state(state["prometheus_up"]),
            "cursor": "unknown" if state["cursor_age_s"] is None else (
                "stale" if state["cursor_age_s"] > self.stale_after_s else "fresh"
            ),
        }
        ok = (
            not state["stale"]
            and state["postgres_up"] is True
            and state["prometheus_up"] is True
            and state["last_cycle_outcome"] == "success"
        )
        return (200 if ok else 503), {
            "status": "ok" if ok else "degraded",
            "checks": checks,
            "stale_after_seconds": self.stale_after_s,
        }

    def prometheus_text(self) -> str:
        state = self.snapshot()
        lines = [
            "# HELP aiops_etl_process_start_time_seconds ETL process start time.",
            "# TYPE aiops_etl_process_start_time_seconds gauge",
            f"aiops_etl_process_start_time_seconds {self.started_at}",
            "# HELP aiops_etl_last_successful_cycle_timestamp_seconds "
            "Last successful ETL cycle completion time.",
            "# TYPE aiops_etl_last_successful_cycle_timestamp_seconds gauge",
            "aiops_etl_last_successful_cycle_timestamp_seconds "
            f"{_number(state['last_cycle_success'])}",
            "# HELP aiops_etl_last_successful_ingestion_timestamp_seconds "
            "Last cycle that advanced or persisted the cursor.",
            "# TYPE aiops_etl_last_successful_ingestion_timestamp_seconds gauge",
            "aiops_etl_last_successful_ingestion_timestamp_seconds "
            f"{_number(state['last_ingestion_success'])}",
            "# HELP aiops_etl_cycle_duration_seconds ETL cycle duration in seconds.",
            "# TYPE aiops_etl_cycle_duration_seconds summary",
            f"aiops_etl_cycle_duration_seconds_sum {state['cycle_duration_sum']}",
            f"aiops_etl_cycle_duration_seconds_count {state['cycle_duration_count']}",
            "# HELP aiops_etl_cycle_duration_last_seconds Duration of the most recent ETL cycle.",
            "# TYPE aiops_etl_cycle_duration_last_seconds gauge",
            f"aiops_etl_cycle_duration_last_seconds {state['last_cycle_duration']}",
            "# HELP aiops_etl_cycles_total ETL cycles by outcome.",
            "# TYPE aiops_etl_cycles_total counter",
            f'aiops_etl_cycles_total{{result="success"}} {state["cycles_total"]["success"]}',
            f'aiops_etl_cycles_total{{result="error"}} {state["cycles_total"]["error"]}',
            "# HELP aiops_etl_rows_extracted_total Feature rows extracted from Prometheus.",
            "# TYPE aiops_etl_rows_extracted_total counter",
            f"aiops_etl_rows_extracted_total {state['rows_extracted_total']}",
            "# HELP aiops_etl_rows_affected_total Feature rows inserted or "
            "updated by PostgreSQL upsert.",
            "# TYPE aiops_etl_rows_affected_total counter",
            f"aiops_etl_rows_affected_total {state['rows_affected_total']}",
            "# HELP aiops_etl_rows_inserted_total Newly created feature rows.",
            "# TYPE aiops_etl_rows_inserted_total counter",
            f"aiops_etl_rows_inserted_total {state['rows_inserted_total']}",
            "# HELP aiops_etl_rows_inserted_last_cycle Rows newly created by "
            "the last successful ETL cycle.",
            "# TYPE aiops_etl_rows_inserted_last_cycle gauge",
            f"aiops_etl_rows_inserted_last_cycle {state['rows_inserted_last_cycle']}",
            "# HELP aiops_etl_rows_updated_total Existing feature rows changed "
            "by PostgreSQL upsert.",
            "# TYPE aiops_etl_rows_updated_total counter",
            f"aiops_etl_rows_updated_total {state['rows_updated_total']}",
            "# HELP aiops_etl_rows_affected_last_cycle Rows affected by the "
            "last successful ETL cycle.",
            "# TYPE aiops_etl_rows_affected_last_cycle gauge",
            f"aiops_etl_rows_affected_last_cycle {state['rows_affected_last_cycle']}",
            "# HELP aiops_etl_errors_total ETL cycle errors by component.",
            "# TYPE aiops_etl_errors_total counter",
            *[
                f'aiops_etl_errors_total{{component="{component}"}} {count}'
                for component, count in sorted(state["errors_total"].items())
            ],
            "# HELP aiops_etl_postgresql_up Last observed PostgreSQL "
            "availability (0 or 1; -1 unknown).",
            "# TYPE aiops_etl_postgresql_up gauge",
            f"aiops_etl_postgresql_up {_bool_number(state['postgres_up'])}",
            "# HELP aiops_etl_prometheus_up Last observed Prometheus "
            "availability (0 or 1; -1 unknown).",
            "# TYPE aiops_etl_prometheus_up gauge",
            f"aiops_etl_prometheus_up {_bool_number(state['prometheus_up'])}",
            "# HELP aiops_etl_prometheus_last_observed_timestamp_seconds "
            "Last successful or failed Prometheus request time.",
            "# TYPE aiops_etl_prometheus_last_observed_timestamp_seconds gauge",
            "aiops_etl_prometheus_last_observed_timestamp_seconds "
            f"{_number(state['prometheus_last_observed'])}",
            "# HELP aiops_etl_cursor_timestamp_seconds Latest committed cursor timestamp.",
            "# TYPE aiops_etl_cursor_timestamp_seconds gauge",
            f"aiops_etl_cursor_timestamp_seconds {_number(state['checkpoint_timestamp'])}",
            "# HELP aiops_etl_cursor_freshness_seconds Age of the committed cursor.",
            "# TYPE aiops_etl_cursor_freshness_seconds gauge",
            f"aiops_etl_cursor_freshness_seconds {_number(state['cursor_age_s'])}",
            "# HELP aiops_etl_ingestion_lag_seconds Difference between latest "
            "closed window and committed cursor.",
            "# TYPE aiops_etl_ingestion_lag_seconds gauge",
            f"aiops_etl_ingestion_lag_seconds {_number(state['ingestion_lag_s'])}",
            "# HELP aiops_etl_stale Whether ETL cycle or committed cursor is stale (0 or 1).",
            "# TYPE aiops_etl_stale gauge",
            f"aiops_etl_stale {int(state['stale'])}",
        ]
        return "\n".join(lines) + "\n"


def _dependency_state(value):
    return "unknown" if value is None else ("up" if value else "down")


def _number(value):
    return -1 if value is None else value


def _bool_number(value):
    return -1 if value is None else int(value)


def make_handler(status: ETLStatus):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/health":
                code, payload = status.health()
                body = json.dumps(payload, sort_keys=True).encode("utf-8") + b"\n"
                content_type = "application/json; charset=utf-8"
            elif self.path == "/metrics":
                code = 200
                body = status.prometheus_text().encode("ascii")
                content_type = "text/plain; version=0.0.4; charset=utf-8"
            else:
                code = 404
                body = b"not found\n"
                content_type = "text/plain; charset=utf-8"
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            # Suppress unstructured HTTP access logs; application events are JSON.
            return

    return Handler


def start_metrics_server(status: ETLStatus, host: str, port: int):
    server = ThreadingHTTPServer((host, port), make_handler(status))
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, name="etl-http", daemon=True)
    thread.start()
    return server
