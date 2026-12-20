import os
import unittest

from dataclasses import replace
from datetime import datetime, timezone, timedelta
from uuid import uuid4

import psycopg

from data.datasets.run_importer import ExperimentRun
from data.datasets.run_repository import (
    RunRepository,
    RunConflictError,
)


@unittest.skipUnless(
    os.getenv("AIOPS_TEST_RUN_DB") == "1",
    "PostgreSQL integration test disabled",
)
class TestRunRepository(unittest.TestCase):

    def setUp(self):

        self.conn = psycopg.connect(
            autocommit=True,
            connect_timeout=5,
        )

        self.addCleanup(self.conn.close)

        # Roll back all synthetic data after each test.
        self.transaction = self.conn.transaction(
            force_rollback=True
        )

        self.transaction.__enter__()

        self.addCleanup(
            self.transaction.__exit__,
            None, None, None,
        )

        self.repository = RunRepository(
            self.conn
        )

        self.run = ExperimentRun(
            run_id=str(uuid4()),
            target_id="s3.lab-api",
            scenario="healthy_variable",
            start_utc=datetime(
                2026, 12, 20, 16, 0,
                tzinfo=timezone.utc,
            ),
            end_utc=None,
            expected_symptoms=[],
            status="running",
            config_hash="unknown",
        )

    def fetch_run(self):

        return self.conn.execute(
            """
            SELECT status, end_utc, config_hash
            FROM public.experiment_runs
            WHERE run_id = %s
            """,
            (self.run.run_id,),
        ).fetchone()

    def completed_run(self):

        return replace(
            self.run,
            status="done",
            end_utc=(
                self.run.start_utc
                + timedelta(hours=1)
            ),
        )

    def test_insert(self):

        result = self.repository.upsert_many(
            [self.run]
        )

        self.assertEqual(result.inserted, 1)
        self.assertEqual(result.updated, 0)

        self.assertEqual(
            self.fetch_run()[0], "running"
        )

    def test_identical_replay(self):

        self.repository.upsert_many([self.run])

        result = self.repository.upsert_many(
            [self.run]
        )

        self.assertEqual(result.inserted, 0)
        self.assertEqual(result.updated, 0)
        self.assertEqual(result.unchanged, 1)

    def test_running_to_done(self):

        self.repository.upsert_many([self.run])

        completed = self.completed_run()

        result = self.repository.upsert_many(
            [completed]
        )

        self.assertEqual(result.updated, 1)

        self.assertEqual(
            self.fetch_run()[0], "done"
        )

        self.assertEqual(
            self.fetch_run()[1],
            completed.end_utc,
        )

    def test_running_to_aborted(self):

        self.repository.upsert_many([self.run])

        aborted = replace(
            self.completed_run(),
            status="aborted",
        )

        result = self.repository.upsert_many(
            [aborted]
        )

        self.assertEqual(result.updated, 1)

        self.assertEqual(
            self.fetch_run()[0], "aborted"
        )

    def test_terminal_state_preserved(self):

        self.repository.upsert_many(
            [self.completed_run()]
        )

        result = self.repository.upsert_many(
            [self.run]
        )

        self.assertEqual(result.unchanged, 1)

        self.assertEqual(
            self.fetch_run()[0], "done"
        )

    def test_conflicting_metadata(self):

        self.repository.upsert_many([self.run])

        conflicting = replace(
            self.run,
            scenario="different_scenario",
        )

        with self.assertRaises(RunConflictError):
            self.repository.upsert_many(
                [conflicting]
            )

    def test_conflicting_terminal_state(self):

        self.repository.upsert_many(
            [self.completed_run()]
        )

        conflicting = replace(
            self.completed_run(),
            status="aborted",
        )

        with self.assertRaises(RunConflictError):
            self.repository.upsert_many(
                [conflicting]
            )

    def test_config_hash_enrichment(self):

        self.repository.upsert_many([self.run])

        enriched = replace(
            self.run,
            config_hash="a" * 64,
        )

        result = self.repository.upsert_many(
            [enriched]
        )

        self.assertEqual(result.updated, 1)

        self.assertEqual(
            self.fetch_run()[2], "a" * 64
        )

        result = self.repository.upsert_many(
            [self.run]
        )

        self.assertEqual(result.unchanged, 1)

        self.assertEqual(
            self.fetch_run()[2], "a" * 64
        )

    def test_atomic_batch_rollback(self):

        conflicting = replace(
            self.run,
            scenario="conflicting_scenario",
        )

        with self.assertRaises(RunConflictError):

            self.repository.upsert_many(
                [self.run, conflicting]
            )

        self.assertIsNone(self.fetch_run())


if __name__ == "__main__":
    unittest.main()
