
"""Tests for phase-aware dataset splitting."""

import unittest

from collections import Counter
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
    PhaseApproval,
    RunApproval,
    label_windows,
)

from data.datasets.dataset_splitter import (
    DatasetSplitError,
    SplitConfig,
    split_dataset,
)


class TestDatasetSplitterPhases(unittest.TestCase):

    def setUp(self):

        self.start = datetime(
            2026, 12, 20, 12,
            tzinfo=timezone.utc,
        )

        self.end = (
            self.start + timedelta(hours=6)
        )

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

    def case(
        self,
        offset,
        minutes=(2, 6, 8, 12, 15),
    ):

        start = (
            self.start
            + timedelta(minutes=offset)
        )

        run = ExperimentRun(
            run_id=str(uuid4()),
            target_id="s3.lab-api",
            scenario="cpu_pressure",
            start_utc=start,
            end_utc=(
                start + timedelta(minutes=16)
            ),
            expected_symptoms=[],
            status="done",
            config_hash="a" * 64,
        )

        phases = (
            PhaseApproval(
                "baseline",
                start,
                start + timedelta(
                    minutes=5,
                    seconds=30,
                ),
            ),
            PhaseApproval(
                "fault",
                start + timedelta(
                    minutes=5,
                    seconds=30,
                ),
                start + timedelta(
                    minutes=10,
                    seconds=30,
                ),
            ),
            PhaseApproval(
                "recovery",
                start + timedelta(
                    minutes=10,
                    seconds=30,
                ),
                run.end_utc,
            ),
        )

        approval = RunApproval(
            label=None,
            evidence_ref="verified-phase-evidence",
            config_hash_verified=True,
            phases=phases,
        )

        features = [
            FeatureRecord(
                target_id=run.target_id,
                window_end=(
                    start + timedelta(minutes=m)
                ),
                metrics={
                    "cpu_pct": 12.5,
                },
                counts={
                    "cpu_pct": 4,
                },
                quality="valid",
                schema_version=1,
                ingested_at=(
                    start + timedelta(
                        minutes=m,
                        seconds=18,
                    )
                ),
            )
            for m in minutes
        ]

        snapshot = DatasetSnapshot(
            captured_at=self.end,
            start_utc=self.start,
            end_utc=self.end,
            target_ids=(run.target_id,),
            features=features,
            runs=[run],
        )

        assignments = label_windows(
            [
                feature.as_window()
                for feature in features
            ],
            [run],
            {
                run.run_id: approval,
            },
        )

        return snapshot, assignments

    def test_cf6c_run_is_excluded_from_every_partition(self):
        snapshot, assignments = self.case(150)
        cf6c = "88cf4ab0-130c-464b-80b0-e3dc54e69e1e"
        snapshot = replace(
            snapshot,
            runs=[replace(snapshot.runs[0], run_id=cf6c)],
        )
        assignments = [
            replace(assignment, run_id=cf6c)
            for assignment in assignments
        ]

        result = split_dataset(snapshot, assignments, self.config)

        self.assertEqual(result.total_rows, 0)
        self.assertEqual(result.run_partitions, {})
        self.assertEqual(
            result.exclusion_counts,
            {"policy_excluded_cf6c": len(assignments)},
        )
        self.assertTrue(
            all(
                item.assignment.run_id == cf6c
                and item.reason == "policy_excluded_cf6c"
                for item in result.excluded_rows
            )
        )

    def test_mixed_labels_in_validation(self):

        snapshot, assignments = self.case(150)

        result = split_dataset(
            snapshot,
            assignments,
            self.config,
        )

        rows = result.partitions["validation"]

        self.assertEqual(
            [
                row.assignment.label
                for row in rows
            ],
            ["normal", "anomaly"],
        )

        self.assertEqual(
            result.run_partitions,
            {
                snapshot.runs[0].run_id:
                "validation"
            },
        )

    def test_mixed_labels_in_test(self):

        snapshot, assignments = self.case(270)

        result = split_dataset(
            snapshot,
            assignments,
            self.config,
        )

        self.assertEqual(
            [
                row.assignment.phase
                for row in result.partitions["test"]
            ],
            ["baseline", "fault"],
        )

        self.assertEqual(
            result.total_rows,
            2,
        )

    def test_entire_phased_run_excluded_from_train(self):

        snapshot, assignments = self.case(30)

        result = split_dataset(
            snapshot,
            assignments,
            self.config,
        )

        self.assertEqual(
            result.total_rows,
            0,
        )

        self.assertEqual(
            result.run_partitions,
            {},
        )

        self.assertEqual(
            result.exclusion_counts[
                "phased_run_in_training_period"
            ],
            2,
        )

    def test_baseline_only_still_excluded_from_train(self):

        snapshot, assignments = self.case(
            30,
            minutes=(2,),
        )

        result = split_dataset(
            snapshot,
            assignments,
            self.config,
        )

        self.assertEqual(
            result.total_rows,
            0,
        )

        self.assertEqual(
            result.exclusion_counts[
                "phased_run_in_training_period"
            ],
            1,
        )

    def test_recovery_and_transition_audit(self):

        snapshot, assignments = self.case(270)

        result = split_dataset(
            snapshot,
            assignments,
            self.config,
        )

        self.assertEqual(
            Counter(
                row.assignment.phase
                for row in result.excluded_rows
            ),
            Counter({
                "transition": 1,
                "recovery": 2,
            }),
        )

        self.assertEqual(
            result.exclusion_counts,
            {
                "phase_transition": 1,
                "recovery_phase": 2,
            },
        )

    def test_audit_accounting(self):

        snapshot, assignments = self.case(30)

        result = split_dataset(
            snapshot,
            assignments,
            self.config,
        )

        self.assertEqual(
            result.total_rows
            + len(result.excluded_rows),
            len(snapshot.features),
        )

        self.assertEqual(
            Counter(
                row.reason
                for row in result.excluded_rows
            ),
            result.exclusion_counts,
        )

    def test_phased_run_crosses_boundary(self):

        snapshot, assignments = self.case(115)

        result = split_dataset(
            snapshot,
            assignments,
            self.config,
        )

        self.assertEqual(
            result.total_rows,
            0,
        )

        self.assertEqual(
            result.exclusion_counts[
                "run_crosses_boundary_or_embargo"
            ],
            2,
        )

    def test_phased_run_in_embargo(self):

        snapshot, assignments = self.case(122)

        result = split_dataset(
            snapshot,
            assignments,
            self.config,
        )

        self.assertEqual(
            result.total_rows,
            0,
        )

        self.assertEqual(
            result.exclusion_counts[
                "run_crosses_boundary_or_embargo"
            ],
            2,
        )

    def test_phase_label_mismatch_rejected(self):

        snapshot, assignments = self.case(270)

        assignments[0] = replace(
            assignments[0],
            label="anomaly",
        )

        with self.assertRaises(DatasetSplitError):

            split_dataset(
                snapshot,
                assignments,
                self.config,
            )

    def test_eligible_recovery_rejected(self):

        snapshot, assignments = self.case(270)

        assignments[3] = replace(
            assignments[3],
            status="eligible",
            label="normal",
            reason=None,
        )

        with self.assertRaises(DatasetSplitError):

            split_dataset(
                snapshot,
                assignments,
                self.config,
            )

    def test_mixed_whole_run_and_phase_approval_rejected(self):

        snapshot, assignments = self.case(270)

        assignments[0] = replace(
            assignments[0],
            phase=None,
        )

        with self.assertRaises(DatasetSplitError):

            split_dataset(
                snapshot,
                assignments,
                self.config,
            )

    def test_legacy_inconsistent_labels_rejected(self):

        snapshot, assignments = self.case(
            270,
            minutes=(2, 8),
        )

        assignments = [
            replace(
                assignment,
                phase=None,
            )
            for assignment in assignments
        ]

        with self.assertRaises(DatasetSplitError):

            split_dataset(
                snapshot,
                assignments,
                self.config,
            )


if __name__ == "__main__":
    unittest.main()
