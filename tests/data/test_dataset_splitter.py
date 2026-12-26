import unittest

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from data.datasets.dataset_reader import (
    DatasetSnapshot,
    FeatureRecord,
)

from data.datasets.run_importer import (
    ExperimentRun,
)

from data.datasets.window_labeler import (
    RunApproval,
    label_windows,
)

from data.datasets.dataset_splitter import (
    SplitConfig,
    DatasetSplitError,
    assign_run_partition,
    split_dataset,
)


class TestDatasetSplitter(unittest.TestCase):

    def setUp(self):

        self.start = datetime(
            2026, 12, 20, 12, 0,
            tzinfo=timezone.utc,
        )

        self.end = self.start + timedelta(hours=6)

        self.config = SplitConfig(
            train_end=(
                self.start + timedelta(hours=2)
            ),
            validation_end=(
                self.start + timedelta(hours=4)
            ),
            history_s=300,
            forecast_horizon_s=300,
        )

        self.train_run = self.make_run(
            0, 60
        )

        self.validation_run = self.make_run(
            150, 210
        )

        self.test_run = self.make_run(
            270, 330
        )

    def make_run(self, start_min, end_min):

        return ExperimentRun(
            run_id=str(uuid4()),
            target_id="s3.lab-api",
            scenario="healthy_variable",
            start_utc=(
                self.start
                + timedelta(minutes=start_min)
            ),
            end_utc=(
                self.start
                + timedelta(minutes=end_min)
            ),
            expected_symptoms=[],
            status="done",
            config_hash="a" * 64,
        )

    def make_feature(self, run):

        return FeatureRecord(
            target_id=run.target_id,
            window_end=(
                run.start_utc
                + timedelta(minutes=10)
            ),
            metrics={
                "cpu_pct": 12.5,
                "ram_pct": 20.0,
            },
            counts={
                "cpu_pct": 4,
                "ram_pct": 4,
            },
            quality="valid",
            schema_version=1,
            ingested_at=(
                run.start_utc
                + timedelta(
                    minutes=10,
                    seconds=18,
                )
            ),
        )

    def make_snapshot(self, runs):

        return DatasetSnapshot(
            captured_at=self.end,
            start_utc=self.start,
            end_utc=self.end,
            target_ids=("s3.lab-api",),
            features=[
                self.make_feature(run)
                for run in runs
            ],
            runs=runs,
        )

    def make_approvals(
        self,
        runs,
        label="normal",
    ):

        return {
            run.run_id: RunApproval(
                label=label,
                evidence_ref="synthetic-test-evidence",
                config_hash_verified=True,
            )
            for run in runs
        }

    def assignments(self, snapshot, approvals=None):

        return label_windows(
            [
                feature.as_window()
                for feature in snapshot.features
            ],
            snapshot.runs,
            approvals,
        )

    def test_embargo_duration(self):

        self.assertEqual(
            self.config.embargo,
            timedelta(minutes=10),
        )

    def test_train_partition(self):

        self.assertEqual(
            assign_run_partition(
                self.train_run,
                self.config,
            ),
            "train",
        )

    def test_validation_partition(self):

        self.assertEqual(
            assign_run_partition(
                self.validation_run,
                self.config,
            ),
            "validation",
        )

    def test_test_partition(self):

        self.assertEqual(
            assign_run_partition(
                self.test_run,
                self.config,
            ),
            "test",
        )

    def test_run_crossing_boundary(self):

        run = self.make_run(100, 160)

        self.assertIsNone(
            assign_run_partition(
                run,
                self.config,
            )
        )

    def test_run_in_embargo(self):

        run = self.make_run(121, 140)

        self.assertIsNone(
            assign_run_partition(
                run,
                self.config,
            )
        )

    def test_unfinished_run(self):

        run = replace(
            self.train_run,
            status="running",
            end_utc=None,
        )

        self.assertIsNone(
            assign_run_partition(
                run,
                self.config,
            )
        )

    def test_complete_split(self):

        runs = [
            self.train_run,
            self.validation_run,
            self.test_run,
        ]

        snapshot = self.make_snapshot(runs)

        result = split_dataset(
            snapshot,
            self.assignments(
                snapshot,
                self.make_approvals(runs),
            ),
            self.config,
        )

        self.assertEqual(
            len(result.partitions["train"]), 1
        )

        self.assertEqual(
            len(result.partitions["validation"]), 1
        )

        self.assertEqual(
            len(result.partitions["test"]), 1
        )

        self.assertEqual(
            result.total_rows, 3
        )

        self.assertEqual(
            len(result.run_partitions), 3
        )

    def test_anomaly_excluded_from_training(self):

        runs = [self.train_run]
        snapshot = self.make_snapshot(runs)

        result = split_dataset(
            snapshot,
            self.assignments(
                snapshot,
                self.make_approvals(
                    runs,
                    label="anomaly",
                ),
            ),
            self.config,
        )

        self.assertEqual(
            len(result.partitions["train"]), 0
        )

        self.assertEqual(
            result.exclusion_counts[
                "anomaly_in_training_period"
            ],
            1,
        )

    def test_anomaly_allowed_in_test(self):

        runs = [self.test_run]
        snapshot = self.make_snapshot(runs)

        result = split_dataset(
            snapshot,
            self.assignments(
                snapshot,
                self.make_approvals(
                    runs,
                    label="anomaly",
                ),
            ),
            self.config,
        )

        self.assertEqual(
            len(result.partitions["test"]), 1
        )

    def test_unreviewed_excluded(self):

        snapshot = self.make_snapshot(
            [self.train_run]
        )

        result = split_dataset(
            snapshot,
            self.assignments(snapshot),
            self.config,
        )

        self.assertEqual(result.total_rows, 0)

        self.assertEqual(
            result.exclusion_counts[
                "ground_truth_not_verified"
            ],
            1,
        )

    def test_provisional_excluded(self):

        run = replace(
            self.train_run,
            config_hash="unknown",
        )

        snapshot = self.make_snapshot([run])

        result = split_dataset(
            snapshot,
            self.assignments(
                snapshot,
                self.make_approvals([run]),
            ),
            self.config,
        )

        self.assertEqual(result.total_rows, 0)

        self.assertEqual(
            result.exclusion_counts[
                "configuration_not_verified"
            ],
            1,
        )

    def test_duplicate_assignment_rejected(self):

        snapshot = self.make_snapshot(
            [self.train_run]
        )

        assignments = self.assignments(
            snapshot,
            self.make_approvals(
                [self.train_run]
            ),
        )

        with self.assertRaises(DatasetSplitError):

            split_dataset(
                snapshot,
                assignments + assignments,
                self.config,
            )

    def test_missing_assignment_rejected(self):

        snapshot = self.make_snapshot(
            [self.train_run]
        )

        with self.assertRaises(DatasetSplitError):

            split_dataset(
                snapshot,
                [],
                self.config,
            )

    def test_no_run_leakage(self):

        runs = [
            self.train_run,
            self.validation_run,
            self.test_run,
        ]

        snapshot = self.make_snapshot(runs)

        result = split_dataset(
            snapshot,
            self.assignments(
                snapshot,
                self.make_approvals(runs),
            ),
            self.config,
        )

        run_sets = {
            partition: {
                row.assignment.run_id
                for row in rows
            }
            for partition, rows
            in result.partitions.items()
        }

        self.assertTrue(
            run_sets["train"].isdisjoint(
                run_sets["validation"]
            )
        )

        self.assertTrue(
            run_sets["train"].isdisjoint(
                run_sets["test"]
            )
        )

        self.assertTrue(
            run_sets["validation"].isdisjoint(
                run_sets["test"]
            )
        )

    def test_invalid_validation_period(self):

        with self.assertRaises(DatasetSplitError):

            SplitConfig(
                train_end=self.config.train_end,
                validation_end=(
                    self.config.train_end
                    + timedelta(minutes=5)
                ),
                history_s=300,
                forecast_horizon_s=300,
            )


if __name__ == "__main__":
    unittest.main()
