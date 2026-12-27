"""ETL health and Prometheus exposition tests."""

import json
import unittest

from dataclasses import dataclass
from urllib.error import HTTPError
from urllib.request import urlopen

from data.etl.observability import ETLStatus, start_metrics_server


@dataclass
class Result:
    checkpoint_before: int | None = 120
    checkpoint_after: int | None = 180
    latest_closed: int = 240
    start: int | None = 180
    extracted_rows: int = 4
    affected_rows: int = 4
    inserted_rows: int = 4


class TestETLStatus(unittest.TestCase):
    def setUp(self):
        self.now = 300.0
        self.status = ETLStatus(
            stale_after_s=120,
            clock=lambda: self.now,
        )

    def test_uninitialized_status_is_unhealthy_and_stale(self):
        code, health = self.status.health()
        self.assertEqual(code, 503)
        self.assertEqual(health["checks"]["etl_cycle"], "stale")
        self.assertIn("aiops_etl_stale 1", self.status.prometheus_text())

    def test_success_records_rows_lag_cursor_and_freshness(self):
        self.status.record_success(Result(), 0.25)

        code, health = self.status.health()
        self.assertEqual(code, 200)
        self.assertEqual(health["checks"]["postgresql"], "up")
        self.assertEqual(health["checks"]["prometheus"], "up")
        snapshot = self.status.snapshot()
        self.assertEqual(snapshot["cursor_age_s"], 120.0)
        self.assertEqual(snapshot["ingestion_lag_s"], 60.0)
        self.assertEqual(snapshot["last_ingestion_success"], 300.0)

        metrics = self.status.prometheus_text()
        self.assertIn("aiops_etl_rows_extracted_total 4", metrics)
        self.assertIn("aiops_etl_rows_affected_total 4", metrics)
        self.assertIn("aiops_etl_rows_inserted_total 4", metrics)
        self.assertIn("aiops_etl_cycle_duration_last_seconds 0.25", metrics)
        self.assertIn("aiops_etl_cursor_freshness_seconds 120.0", metrics)
        self.assertIn("aiops_etl_ingestion_lag_seconds 60.0", metrics)

    def test_no_new_windows_does_not_claim_prometheus_available(self):
        result = Result(
            checkpoint_before=180,
            checkpoint_after=180,
            latest_closed=240,
            start=None,
            extracted_rows=0,
            affected_rows=0,
            inserted_rows=0,
        )

        self.status.record_success(result, 0.1)

        code, health = self.status.health()
        self.assertEqual(code, 503)
        self.assertEqual(health["checks"]["prometheus"], "unknown")
        self.assertIsNone(self.status.snapshot()["prometheus_up"])

    def test_no_new_windows_preserves_last_prometheus_up_observation(self):
        self.status.record_success(Result(), 0.1)
        observed_at = self.status.snapshot()["prometheus_last_observed"]
        self.now += 30

        self.status.record_success(
            Result(
                checkpoint_before=180,
                checkpoint_after=180,
                latest_closed=240,
                start=None,
                extracted_rows=0,
                affected_rows=0,
                inserted_rows=0,
            ),
            0.1,
        )

        state = self.status.snapshot()
        self.assertIs(state["prometheus_up"], True)
        self.assertEqual(state["prometheus_last_observed"], observed_at)

    def test_no_new_windows_preserves_last_prometheus_down_observation(self):
        self.status.record_failure("prometheus", 0.1)
        observed_at = self.status.snapshot()["prometheus_last_observed"]
        self.now += 30

        self.status.record_success(
            Result(
                checkpoint_before=180,
                checkpoint_after=180,
                latest_closed=240,
                start=None,
                extracted_rows=0,
                affected_rows=0,
                inserted_rows=0,
            ),
            0.1,
        )

        state = self.status.snapshot()
        self.assertIs(state["prometheus_up"], False)
        self.assertEqual(state["prometheus_last_observed"], observed_at)

    def test_cursor_age_marks_status_stale(self):
        self.status.record_success(Result(), 0.1)
        self.now = 301.0
        self.status.record_success(
            Result(checkpoint_before=180, checkpoint_after=180, latest_closed=240,
                   extracted_rows=0, affected_rows=0),
            0.1,
        )
        self.now = 421.0
        code, health = self.status.health()
        self.assertEqual(code, 503)
        self.assertEqual(health["checks"]["cursor"], "stale")

    def test_postgres_and_prometheus_failures_are_distinguished(self):
        self.status.record_success(Result(), 0.1)
        self.status.record_failure("postgres", 0.4)
        code, health = self.status.health()
        self.assertEqual(code, 503)
        self.assertEqual(health["checks"]["postgresql"], "down")
        self.assertEqual(health["checks"]["prometheus"], "up")
        self.assertEqual(health["checks"]["etl_cycle"], "error")
        self.assertIn('aiops_etl_errors_total{component="postgres"} 1',
                      self.status.prometheus_text())

        self.status.record_failure("prometheus", 0.2)
        code, health = self.status.health()
        self.assertEqual(code, 503)
        self.assertEqual(health["checks"]["prometheus"], "down")

    def test_http_endpoints_and_unknown_path(self):
        server = start_metrics_server(self.status, "127.0.0.1", 0)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        address = f"http://127.0.0.1:{server.server_port}"

        with self.assertRaises(HTTPError) as error:
            urlopen(address + "/health", timeout=2)
        self.assertEqual(error.exception.code, 503)
        body = json.loads(error.exception.read())
        self.assertEqual(body["status"], "degraded")

        response = urlopen(address + "/metrics", timeout=2)
        self.assertEqual(response.status, 200)
        self.assertIn(b"aiops_etl_postgresql_up -1", response.read())

        self.status.record_success(Result(), 0.1)
        response = urlopen(address + "/health", timeout=2)
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(response.read())["status"], "ok")

        with self.assertRaises(HTTPError) as error:
            urlopen(address + "/unknown", timeout=2)
        self.assertEqual(error.exception.code, 404)

    def test_stale_threshold_must_be_positive(self):
        with self.assertRaises(ValueError):
            ETLStatus(stale_after_s=0)


if __name__ == "__main__":
    unittest.main()
