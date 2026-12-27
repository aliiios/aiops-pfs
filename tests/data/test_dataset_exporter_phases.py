
"""Tests for phase-aware dataset export and exclusion audit."""

import csv
import json
import unittest

from dataclasses import replace
from datetime import timedelta

import test_dataset_exporter as base

from data.datasets.dataset_exporter import (
    DatasetExportError,
    build_manifest,
    export_dataset,
    sha256_file,
)

from data.datasets.dataset_splitter import (
    SplitExclusion,
    split_dataset,
)

from data.datasets.window_labeler import (
    PhaseApproval,
    RunApproval,
    label_windows,
)


class TestDatasetExporterPhases(unittest.TestCase):

    def setUp(self):

        self.fixture = base.TestDatasetExporter()

        self.addCleanup(
            self.fixture.doCleanups
        )

        self.fixture.setUp()

        f = self.fixture

        run = f.runs[-1]

        start = run.start_utc

        features = list(
            f.features[:2]
        )

        for minute in (10, 16, 20, 30):

            end = (
                start
                + timedelta(minutes=minute)
            )

            features.append(
                replace(
                    f.features[-1],
                    window_end=end,
                    ingested_at=(
                        end
                        + timedelta(seconds=18)
                    ),
                )
            )

        self.snapshot = replace(
            f.snapshot,
            features=features,
        )

        approvals = {
            item.run_id: RunApproval(
                label="normal",
                evidence_ref="healthy-evidence",
                config_hash_verified=True,
            )
            for item in f.runs[:2]
        }

        approvals[run.run_id] = RunApproval(
            label=None,
            evidence_ref="phase-evidence",
            config_hash_verified=True,
            phases=(
                PhaseApproval(
                    "baseline",
                    start,
                    start + timedelta(
                        minutes=15,
                        seconds=30,
                    ),
                ),
                PhaseApproval(
                    "fault",
                    start + timedelta(
                        minutes=15,
                        seconds=30,
                    ),
                    start + timedelta(
                        minutes=25,
                        seconds=30,
                    ),
                ),
                PhaseApproval(
                    "recovery",
                    start + timedelta(
                        minutes=25,
                        seconds=30,
                    ),
                    run.end_utc,
                ),
            ),
        )

        self.assignments = label_windows(
            [
                feature.as_window()
                for feature in features
            ],
            f.runs,
            approvals,
        )

        self.result = split_dataset(
            self.snapshot,
            self.assignments,
            f.config,
        )

    def export(self, result=None):

        f = self.fixture

        return export_dataset(
            self.snapshot,
            (
                self.result
                if result is None
                else result
            ),
            f.root,
            "dataset-v2",
            f.revision,
        )

    def read_csv(self, path):

        with path.open(
            encoding="utf-8",
            newline="",
        ) as file:

            return list(
                csv.DictReader(file)
            )

    def test_mixed_phase_ground_truth(self):

        path = self.export()

        rows = self.read_csv(
            path / "test" / "ground_truth.csv"
        )

        self.assertEqual(
            [
                (row["phase"], row["label"])
                for row in rows
            ],
            [
                ("baseline", "normal"),
                ("fault", "anomaly"),
            ],
        )

        self.assertEqual(
            len({
                row["run_id"]
                for row in rows
            }),
            1,
        )

    def test_phase_audit(self):

        path = self.export()

        rows = self.read_csv(
            path / "phase_audit.csv"
        )

        self.assertEqual(
            [
                (
                    row["phase"],
                    row["exclusion_reason"],
                )
                for row in rows
            ],
            [
                (
                    "transition",
                    "phase_transition",
                ),
                (
                    "recovery",
                    "recovery_phase",
                ),
            ],
        )

        self.assertTrue(
            all(
                row["label"] == ""
                and row["assignment_status"]
                == "excluded"
                for row in rows
            )
        )

    def test_manifest_records_policy_excluded_cf6c_metadata(self):
        cf6c = "88cf4ab0-130c-464b-80b0-e3dc54e69e1e"
        source_run = self.snapshot.runs[0]
        run = replace(
            source_run,
            run_id=cf6c,
            scenario="container_failure_validation",
        )
        snapshot = replace(
            self.snapshot,
            runs=[run],
            features=[self.snapshot.features[0]],
        )
        assignments = label_windows(
            [snapshot.features[0].as_window()],
            [run],
            {
                cf6c: RunApproval(
                    label="anomaly",
                    evidence_ref="synthetic-test-evidence",
                    config_hash_verified=True,
                ),
            },
        )
        result = split_dataset(snapshot, assignments, self.fixture.config)

        manifest = build_manifest(
            snapshot,
            result,
            "dataset-v2-cf6c-audit",
            self.fixture.revision,
            {},
            {},
        )

        self.assertEqual(manifest["runs"], [])
        self.assertEqual(
            manifest["split_policy"]["excluded_run_ids"],
            [cf6c],
        )
        self.assertEqual(
            manifest["excluded_runs"],
            [{
                "run_id": cf6c,
                "reason": "policy_excluded_cf6c",
                "target_id": run.target_id,
                "scenario": "container_failure_validation",
                "status": run.status,
                "start_utc": run.start_utc.isoformat(),
                "end_utc": run.end_utc.isoformat(),
                "config_hash": run.config_hash,
            }],
        )

    def test_manifest_phase_statistics(self):

        path = self.export()

        manifest = json.loads(
            (path / "manifest.json").read_text()
        )

        self.assertEqual(
            manifest["partitions"]["test"][
                "phase_counts"
            ],
            {
                "baseline": 1,
                "fault": 1,
            },
        )

        self.assertEqual(
            manifest["phase_audit"][
                "phase_counts"
            ],
            {
                "recovery": 1,
                "transition": 1,
            },
        )

        self.assertEqual(
            manifest["phase_audit"]["row_count"],
            2,
        )

        self.assertEqual(
            manifest["total_rows"]
            + manifest["phase_audit"]["row_count"],
            len(self.snapshot.features),
        )

    def test_audit_sha256(self):

        path = self.export()

        manifest = json.loads(
            (path / "manifest.json").read_text()
        )

        digest = sha256_file(
            path / "phase_audit.csv"
        )

        self.assertEqual(
            manifest["files"]["phase_audit.csv"][
                "sha256"
            ],
            digest,
        )

        self.assertIn(
            f"{digest}  phase_audit.csv",
            (path / "SHA256SUMS")
            .read_text()
            .splitlines(),
        )

    def test_duplicate_excluded_window_rejected(self):

        result = replace(
            self.result,
            excluded_rows=(
                self.result.excluded_rows
                + [self.result.excluded_rows[0]]
            ),
        )

        with self.assertRaises(DatasetExportError):

            self.export(result)

    def test_missing_audit_window_rejected(self):

        result = replace(
            self.result,
            excluded_rows=(
                self.result.excluded_rows[:1]
            ),
        )

        with self.assertRaises(DatasetExportError):

            self.export(result)

    def test_incorrect_exclusion_counts_rejected(self):

        result = replace(
            self.result,
            exclusion_counts={
                "recovery_phase": 2,
            },
        )

        with self.assertRaises(DatasetExportError):

            self.export(result)

    def test_export_and_exclusion_overlap_rejected(self):

        assignment = (
            self.result
            .partitions["test"][0]
            .assignment
        )

        result = replace(
            self.result,
            excluded_rows=(
                self.result.excluded_rows
                + [
                    SplitExclusion(
                        assignment,
                        "invalid_overlap",
                    )
                ]
            ),
        )

        with self.assertRaises(DatasetExportError):

            self.export(result)

    def test_unknown_excluded_key_rejected(self):

        item = self.result.excluded_rows[0]

        invalid = replace(
            item,
            assignment=replace(
                item.assignment,
                target_id="unknown.target",
            ),
        )

        result = replace(
            self.result,
            excluded_rows=[
                invalid,
                *self.result.excluded_rows[1:],
            ],
        )

        with self.assertRaises(DatasetExportError):

            self.export(result)

    def test_audit_empty_has_header(self):

        path = self.fixture.export()

        with (
            path / "phase_audit.csv"
        ).open(
            encoding="utf-8",
            newline="",
        ) as file:

            reader = csv.DictReader(file)

            self.assertIn(
                "phase",
                reader.fieldnames,
            )

            self.assertEqual(
                list(reader),
                [],
            )

    def test_invalid_exported_phase_rejected(self):

        partitions = {
            name: list(rows)
            for name, rows
            in self.result.partitions.items()
        }

        row = partitions["test"][0]

        partitions["test"][0] = replace(
            row,
            assignment=replace(
                row.assignment,
                phase="recovery",
            ),
        )

        with self.assertRaises(DatasetExportError):

            self.export(
                replace(
                    self.result,
                    partitions=partitions,
                )
            )


if __name__ == "__main__":
    unittest.main()
