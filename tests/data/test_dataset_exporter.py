
import csv
import fcntl
import os
import signal
import json
import tempfile
import unittest

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch

from data.datasets.dataset_reader import (
    DatasetSnapshot,
    FeatureRecord,
    METRIC_COLUMNS,
)

from data.datasets.run_importer import ExperimentRun

from data.datasets.window_labeler import (
    RunApproval,
    label_windows,
)

from data.datasets.dataset_splitter import (
    SplitConfig,
    split_dataset,
)

from data.datasets.dataset_exporter import (
    DatasetExportError,
    export_dataset,
    sha256_file,
)


class TestDatasetExporter(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()

        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)

        self.start = datetime(
            2026, 12, 20, 12, 0,
            tzinfo=timezone.utc,
        )

        self.end = (
            self.start + timedelta(hours=6)
        )

        self.revision = "a" * 40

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

        self.runs = [
            self.make_run(0, 60),
            self.make_run(150, 210),
            self.make_run(270, 330),
        ]

        self.features = [
            self.make_feature(run)
            for run in self.runs
        ]

        self.snapshot = DatasetSnapshot(
            captured_at=self.end,
            start_utc=self.start,
            end_utc=self.end,
            target_ids=("s3.lab-api",),
            features=self.features,
            runs=self.runs,
        )

        approvals = {
            run.run_id: RunApproval(
                label=(
                    "anomaly"
                    if run == self.runs[-1]
                    else "normal"
                ),
                evidence_ref="synthetic-evidence",
                config_hash_verified=True,
            )
            for run in self.runs
        }

        self.assignments = label_windows(
            [
                feature.as_window()
                for feature in self.features
            ],
            self.runs,
            approvals,
        )

        self.result = split_dataset(
            self.snapshot,
            self.assignments,
            self.config,
        )

    def make_run(self, start_min, end_min):

        return ExperimentRun(
            run_id=str(uuid4()),
            target_id="s3.lab-api",
            scenario="test_scenario",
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
            config_hash="b" * 64,
        )

    def make_feature(self, run):

        metrics = {
            name: None
            for name in METRIC_COLUMNS
        }

        metrics.update({
            "cpu_pct": 12.5,
            "ram_pct": 20.0,
            "latency_ms": 45.0,
            "err_pct": 0.0,
            "availability": 1,
        })

        window_end = (
            run.start_utc
            + timedelta(minutes=10)
        )

        return FeatureRecord(
            target_id=run.target_id,
            window_end=window_end,
            metrics=metrics,
            counts={
                name: 4
                for name, value in metrics.items()
                if value is not None
            },
            quality="valid",
            schema_version=1,
            ingested_at=(
                window_end
                + timedelta(seconds=18)
            ),
        )

    def export(self, version="dataset-v1"):

        return export_dataset(
            self.snapshot,
            self.result,
            self.root,
            version,
            self.revision,
        )

    def test_complete_export(self):

        path = self.export()

        for partition in (
            "train", "validation", "test"
        ):

            self.assertTrue(
                (path / partition / "features.csv")
                .is_file()
            )

            self.assertTrue(
                (path / partition / "ground_truth.csv")
                .is_file()
            )

        self.assertTrue(
            (path / "phase_audit.csv").is_file()
        )

        self.assertTrue(
            (path / "manifest.json").is_file()
        )

        self.assertTrue(
            (path / "SHA256SUMS").is_file()
        )

    def test_no_label_leakage(self):

        path = self.export()

        with (
            path / "train" / "features.csv"
        ).open(encoding="utf-8") as file:

            reader = csv.DictReader(file)

            for name in (
                "label",
                "run_id",
                "partition",
                "evidence_ref",
                "phase",
            ):
                self.assertNotIn(
                    name,
                    reader.fieldnames,
                )

    def test_ground_truth_separate(self):

        path = self.export()

        with (
            path / "test" / "ground_truth.csv"
        ).open(encoding="utf-8") as file:

            row = next(
                csv.DictReader(file)
            )

        self.assertEqual(
            row["label"], "anomaly"
        )

        self.assertEqual(
            row["run_id"],
            self.runs[-1].run_id,
        )

        self.assertEqual(
            row["phase"], ""
        )

    def test_null_preserved(self):

        path = self.export()

        with (
            path / "train" / "features.csv"
        ).open(encoding="utf-8") as file:

            row = next(
                csv.DictReader(file)
            )

        self.assertEqual(
            row["disk_pct"], ""
        )

        self.assertEqual(
            row["err_pct"], "0.0"
        )

    def test_manifest_metadata(self):

        path = self.export()

        manifest = json.loads(
            (path / "manifest.json").read_text()
        )

        self.assertEqual(
            manifest["manifest_version"], 2
        )

        self.assertEqual(
            manifest["dataset_version"],
            "dataset-v1",
        )

        self.assertEqual(
            manifest["source_git_commit"],
            self.revision,
        )

        self.assertEqual(
            manifest["total_rows"], 3
        )

        self.assertEqual(
            manifest["split_policy"]["embargo_s"],
            600,
        )

        self.assertEqual(
            len(manifest["runs"]), 3
        )

        self.assertEqual(
            len(manifest["files"]), 7
        )

    def test_sha256_integrity(self):

        path = self.export()

        lines = (
            path / "SHA256SUMS"
        ).read_text().splitlines()

        self.assertEqual(len(lines), 8)

        for line in lines:

            digest, relative = line.split(
                "  ", 1
            )

            self.assertEqual(
                sha256_file(
                    path / relative
                ),
                digest,
            )

    def test_existing_version_rejected(self):

        path = self.export()

        original = sha256_file(
            path / "manifest.json"
        )

        with self.assertRaises(DatasetExportError):

            self.export()

        self.assertEqual(
            sha256_file(
                path / "manifest.json"
            ),
            original,
        )

    def test_invalid_version_rejected(self):

        with self.assertRaises(DatasetExportError):

            self.export("../invalid")

    def test_empty_partition_rejected(self):

        partitions = {
            name: list(rows)
            for name, rows
            in self.result.partitions.items()
        }

        partitions["validation"] = []

        self.result = replace(
            self.result,
            partitions=partitions,
        )

        with self.assertRaises(DatasetExportError):

            self.export()

    def test_reproducible_export(self):

        first = self.export()

        second = export_dataset(
            self.snapshot,
            self.result,
            self.root / "second",
            "dataset-v1",
            self.revision,
        )

        self.assertEqual(
            (first / "SHA256SUMS").read_bytes(),
            (second / "SHA256SUMS").read_bytes(),
        )

    def test_non_finite_metric_rejected(self):

        self.features[0].metrics[
            "cpu_pct"
        ] = float("nan")

        with self.assertRaises(DatasetExportError):

            self.export()

        self.assertFalse(
            (self.root / "dataset-v1").exists()
        )

        self.assertEqual(
            sorted(
                item.name
                for item in self.root.iterdir()
            ),
            [".dataset-v1.lock"],
        )


    def test_active_publication_lock_rejected(self):

        lock = self.root / ".dataset-v1.lock"

        with lock.open("a+b") as handle:

            fcntl.flock(
                handle.fileno(),
                fcntl.LOCK_EX | fcntl.LOCK_NB,
            )

            with self.assertRaisesRegex(
                DatasetExportError,
                "already locked",
            ):

                self.export()

        self.assertFalse(
            (self.root / "dataset-v1").exists()
        )

        path = self.export()

        self.assertTrue(
            (path / "manifest.json").is_file()
        )


    def test_stale_lock_file_does_not_block_export(self):

        lock = self.root / ".dataset-v1.lock"

        lock.touch()

        path = self.export()

        self.assertTrue(path.is_dir())

        self.assertTrue(lock.is_file())


    def test_stale_staging_is_recovered(self):

        staging = self.root / ".dataset-v1.staging"

        staging.mkdir()

        (staging / "incomplete.csv").write_text(
            "incomplete dataset",
            encoding="utf-8",
        )

        path = self.export()

        self.assertTrue(
            (path / "manifest.json").is_file()
        )

        self.assertFalse(staging.exists())

        self.assertFalse(
            (path / "incomplete.csv").exists()
        )


    def test_staging_for_other_version_is_preserved(self):

        other = self.root / ".dataset-v1-extra.staging"

        other.mkdir()

        marker = other / "marker.txt"

        marker.write_text("preserve")

        self.export()

        self.assertEqual(
            marker.read_text(),
            "preserve",
        )


    def test_staging_symlink_is_rejected(self):

        external = self.root / "external"

        external.mkdir()

        marker = external / "marker.txt"

        marker.write_text("preserve")

        staging = self.root / ".dataset-v1.staging"

        staging.symlink_to(
            external,
            target_is_directory=True,
        )

        with self.assertRaisesRegex(
            DatasetExportError,
            "symbolic link",
        ):

            self.export()

        self.assertEqual(
            marker.read_text(),
            "preserve",
        )


    def test_legacy_lock_directory_is_rejected(self):

        lock = self.root / ".dataset-v1.lock"

        lock.mkdir()

        with self.assertRaises(
            DatasetExportError
        ):

            self.export()

        self.assertTrue(lock.is_dir())


    def test_recovery_after_sigkill(self):

        pid = os.fork()

        if pid == 0:

            def kill_during_publication(*args, **kwargs):

                os.kill(
                    os.getpid(),
                    signal.SIGKILL,
                )

            try:

                with patch(
                    "data.datasets.dataset_exporter.write_partition",
                    side_effect=kill_during_publication,
                ):

                    self.export()

            except BaseException:

                os._exit(1)

            os._exit(2)

        _, status = os.waitpid(pid, 0)

        self.assertTrue(
            os.WIFSIGNALED(status)
        )

        self.assertEqual(
            os.WTERMSIG(status),
            signal.SIGKILL,
        )

        staging = self.root / ".dataset-v1.staging"

        self.assertTrue(staging.is_dir())

        self.assertFalse(
            (self.root / "dataset-v1").exists()
        )

        path = self.export()

        self.assertTrue(
            (path / "manifest.json").is_file()
        )

        self.assertFalse(staging.exists())


if __name__ == "__main__":
    unittest.main()
