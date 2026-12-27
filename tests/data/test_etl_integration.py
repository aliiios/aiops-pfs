
"""PostgreSQL integration tests for the AIOps ETL."""

import os
import unittest

from datetime import datetime, timezone, timedelta
from uuid import uuid4

import psycopg

from data.etl.catalog import load_catalog
from data.etl.pipeline import run_once
from data.etl.repository import FeatureRepository
from data.etl.prometheus_client import PrometheusError
from data.etl.observability import ETLStatus


TARGET_IDS = {
    "s1.host",
    "s2.host",
    "s3.host",
    "s3.lab-api",
}


class FakePrometheus:
    """Deterministic Prometheus replacement."""

    def __init__(self, catalog):
        self.catalog = catalog
        self.fail = False

        self.metric_names = {
            spec.prometheus_name: name
            for name, spec in catalog.metrics.items()
        }

    def query_raw_range(self, metric_name, start, end):
        if self.fail:
            raise PrometheusError(
                "Simulated Prometheus outage"
            )

        name = self.metric_names[metric_name]

        return {
            target_id: {
                timestamp: 1.0
                for timestamp in range(start + 15, end + 1, 15)
            }
            for target_id in TARGET_IDS
            if name in self.catalog.required_metrics_for(
                target_id
            )
        }


@unittest.skipUnless(
    os.getenv("M2_RUN_PG_INTEGRATION") == "1",
    "PostgreSQL integration tests are disabled",
)
class TestETLIntegration(unittest.TestCase):

    def test_ingestion_outage_and_recovery(self):

        # Safety check: use only the local development DB.
        self.assertEqual(os.getenv("PGHOST"), "127.0.0.1")
        self.assertEqual(
            os.getenv("PGPORT"),
            os.getenv("M2_TEST_PG_PORT", "15432"),
        )
        self.assertEqual(os.getenv("PGDATABASE"), "aiops")

        catalog = load_catalog()
        client = FakePrometheus(catalog)

        source = f"etl-integration-{uuid4()}"

        now = datetime(
            2000, 1, 2, 0, 5, 30,
            tzinfo=timezone.utc,
        )

        latest = int(now.timestamp()) // 60 * 60

        range_start = datetime.fromtimestamp(
            latest - 60,
            tz=timezone.utc,
        )

        range_end = datetime.fromtimestamp(
            latest + 120,
            tz=timezone.utc,
        )

        with psycopg.connect(
            autocommit=True,
            connect_timeout=5,
            options="-c timezone=UTC",
        ) as conn:

            repository = FeatureRepository(conn)

            def count_rows():
                return conn.execute(
                    """
                    SELECT COUNT(*)
                    FROM public.features
                    WHERE window_end BETWEEN %s AND %s
                    """,
                    (range_start, range_end),
                ).fetchone()[0]

            self.assertEqual(count_rows(), 0)

            with conn.transaction(force_rollback=True):

                # 1. Initial ingestion of two windows.
                first = run_once(
                    client,
                    catalog,
                    repository,
                    source=source,
                    bootstrap_windows=2,
                    now=now,
                )

                self.assertEqual(first.extracted_rows, 8)
                self.assertEqual(first.affected_rows, 8)
                self.assertEqual(first.inserted_rows, 8)
                self.assertEqual(
                    first.quality_counts, {"valid": 8}
                )
                self.assertEqual(
                    repository.get_checkpoint(source),
                    latest,
                )
                self.assertEqual(count_rows(), 8)

                # Runtime health state reflects the real PostgreSQL commit and
                # fake-Prometheus extraction from this integration cycle.
                status_clock = lambda: now.timestamp() + 30
                status = ETLStatus(clock=status_clock)
                status.record_success(first, 0.125)
                code, health = status.health()
                self.assertEqual(code, 200)
                self.assertEqual(health["checks"]["postgresql"], "up")
                self.assertEqual(health["checks"]["prometheus"], "up")
                self.assertIn("aiops_etl_rows_affected_total 8",
                              status.prometheus_text())

                # 2. No-op when already up to date.
                replay = run_once(
                    client,
                    catalog,
                    repository,
                    source=source,
                    now=now,
                )

                self.assertEqual(replay.affected_rows, 0)
                self.assertEqual(replay.inserted_rows, 0)
                self.assertEqual(count_rows(), 8)

                # 3. Simulated network outage.
                client.fail = True

                later = now + timedelta(minutes=2)

                with self.assertRaises(PrometheusError):
                    run_once(
                        client,
                        catalog,
                        repository,
                        source=source,
                        now=later,
                    )

                self.assertEqual(
                    repository.get_checkpoint(source),
                    latest,
                )
                self.assertEqual(count_rows(), 8)

                # 4. Recovery after the outage.
                client.fail = False

                recovered = run_once(
                    client,
                    catalog,
                    repository,
                    source=source,
                    now=later,
                )

                self.assertEqual(
                    recovered.extracted_rows, 8
                )
                self.assertEqual(
                    recovered.affected_rows, 8
                )
                self.assertEqual(recovered.inserted_rows, 8)
                self.assertEqual(
                    recovered.remaining_windows, 0
                )

                self.assertEqual(
                    repository.get_checkpoint(source),
                    latest + 120,
                )

                self.assertEqual(count_rows(), 16)

            # 5. Verify test data isolation.
            self.assertEqual(count_rows(), 0)
            self.assertIsNone(
                repository.get_checkpoint(source)
            )


if __name__ == "__main__":
    unittest.main()
