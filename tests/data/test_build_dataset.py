import json
import tempfile
import unittest

from contextlib import redirect_stdout
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from io import StringIO
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from data.datasets.dataset_reader import (
    DatasetSnapshot,
)

from data.datasets.run_importer import (
    ExperimentRun,
)

from data.datasets.dataset_splitter import (
    SplitConfig,
)

from data.datasets.build_dataset import (
    DatasetBuildError,
    load_approvals,
    prepare_dataset,
    summarize,
    main,
)


class TestBuildDataset(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()

        self.addCleanup(
            self.temp.cleanup
        )

        self.path = (
            Path(self.temp.name)
            / "approvals.json"
        )

        self.start = datetime(
            2026, 12, 20, 12, 0,
            tzinfo=timezone.utc,
        )

        self.end = (
            self.start + timedelta(hours=6)
        )

        self.run = ExperimentRun(
            run_id=str(uuid4()),
            target_id="s3.lab-api",
            scenario="healthy_variable",
            start_utc=self.start,
            end_utc=(
                self.start + timedelta(hours=1)
            ),
            expected_symptoms=[],
            status="done",
            config_hash="a" * 64,
        )

        self.snapshot = DatasetSnapshot(
            captured_at=self.end,
            start_utc=self.start,
            end_utc=self.end,
            target_ids=("s3.lab-api",),
            features=[],
            runs=[self.run],
        )

        self.record = {
            "run_id": self.run.run_id,
            "label": "normal",
            "evidence_ref": "synthetic-evidence",
            "config_hash": "a" * 64,
            "config_hash_verified": True,
        }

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

        self.arguments = [
            "--start", "2026-12-20T12:00:00Z",
            "--end", "2026-12-20T18:00:00Z",
            "--target", "s3.lab-api",
            "--train-end", "2026-12-20T14:00:00Z",
            "--validation-end",
            "2026-12-20T16:00:00Z",
            "--history-s", "300",
        ]

    def write_approvals(
        self,
        records,
        version=1,
    ):

        self.path.write_text(
            json.dumps({
                "version": version,
                "runs": records,
            }),
            encoding="utf-8",
        )

    def test_valid_approval(self):

        self.write_approvals(
            [self.record]
        )

        approvals = load_approvals(
            self.path,
            self.snapshot,
        )

        approval = approvals[
            self.run.run_id
        ]

        self.assertEqual(
            approval.label, "normal"
        )

        self.assertTrue(
            approval.config_hash_verified
        )

    def test_provisional_approval(self):

        self.record["config_hash"] = None

        self.record[
            "config_hash_verified"
        ] = False

        self.write_approvals(
            [self.record]
        )

        approvals = load_approvals(
            self.path,
            self.snapshot,
        )

        self.assertFalse(
            approvals[
                self.run.run_id
            ].config_hash_verified
        )

    def test_unknown_run_rejected(self):

        self.record["run_id"] = str(
            uuid4()
        )

        self.write_approvals(
            [self.record]
        )

        with self.assertRaises(
            DatasetBuildError
        ):

            load_approvals(
                self.path,
                self.snapshot,
            )

    def test_duplicate_approval_rejected(self):

        self.write_approvals(
            [self.record, self.record]
        )

        with self.assertRaises(
            DatasetBuildError
        ):

            load_approvals(
                self.path,
                self.snapshot,
            )

    def test_hash_mismatch_rejected(self):

        self.record[
            "config_hash"
        ] = "b" * 64

        self.write_approvals(
            [self.record]
        )

        with self.assertRaises(
            DatasetBuildError
        ):

            load_approvals(
                self.path,
                self.snapshot,
            )

    def test_unknown_config_cannot_be_verified(self):

        snapshot = replace(
            self.snapshot,
            runs=[
                replace(
                    self.run,
                    config_hash="unknown",
                )
            ],
        )

        self.record[
            "config_hash"
        ] = None

        self.write_approvals(
            [self.record]
        )

        with self.assertRaises(
            DatasetBuildError
        ):

            load_approvals(
                self.path,
                snapshot,
            )

    def test_unfinished_run_rejected(self):

        snapshot = replace(
            self.snapshot,
            runs=[
                replace(
                    self.run,
                    status="running",
                    end_utc=None,
                )
            ],
        )

        self.write_approvals(
            [self.record]
        )

        with self.assertRaises(
            DatasetBuildError
        ):

            load_approvals(
                self.path,
                snapshot,
            )

    def test_missing_evidence_rejected(self):

        self.record[
            "evidence_ref"
        ] = ""

        self.write_approvals(
            [self.record]
        )

        with self.assertRaises(
            DatasetBuildError
        ):

            load_approvals(
                self.path,
                self.snapshot,
            )

    def test_unsupported_version(self):

        self.write_approvals(
            [self.record],
            version=3,
        )

        with self.assertRaises(
            DatasetBuildError
        ):

            load_approvals(
                self.path,
                self.snapshot,
            )

    def test_empty_dataset_summary(self):

        result = prepare_dataset(
            self.snapshot,
            {},
            self.config,
        )

        summary = summarize(
            self.snapshot,
            result,
            approval_count=0,
        )

        self.assertFalse(
            summary["ready_for_export"]
        )

        self.assertEqual(
            summary["total_rows"],
            0,
        )

        self.assertEqual(
            len(summary["empty_partitions"]),
            3,
        )

    @patch(
        "data.datasets.build_dataset.export_dataset"
    )
    @patch(
        "data.datasets.build_dataset.DatasetReader"
    )
    @patch(
        "data.datasets.build_dataset.psycopg.connect"
    )
    def test_dry_run_never_exports(
        self,
        connect,
        reader,
        exporter,
    ):

        reader.return_value.read_snapshot.return_value = (
            self.snapshot
        )

        with redirect_stdout(StringIO()):

            exit_code = main(
                self.arguments
            )

        self.assertEqual(exit_code, 0)

        exporter.assert_not_called()

    @patch(
        "data.datasets.build_dataset.export_dataset"
    )
    @patch(
        "data.datasets.build_dataset.DatasetReader"
    )
    @patch(
        "data.datasets.build_dataset.psycopg.connect"
    )
    def test_empty_publication_rejected(
        self,
        connect,
        reader,
        exporter,
    ):

        self.write_approvals([])

        reader.return_value.read_snapshot.return_value = (
            self.snapshot
        )

        arguments = self.arguments + [
            "--publish",
            "--approvals", str(self.path),
            "--output-root", self.temp.name,
            "--version", "dataset-v1",
            "--source-revision", "a" * 40,
        ]

        with redirect_stdout(StringIO()):

            exit_code = main(arguments)

        self.assertEqual(exit_code, 1)

        exporter.assert_not_called()


if __name__ == "__main__":
    unittest.main()
