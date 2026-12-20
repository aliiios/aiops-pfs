
"""Tests for phase-aware dataset construction."""

import unittest

from dataclasses import replace
from datetime import timedelta
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

import test_build_dataset as base

from data.datasets.dataset_reader import (
    FeatureRecord,
)

from data.datasets.build_dataset import (
    DatasetBuildError,
    load_approvals,
    prepare_dataset,
    summarize,
    main,
)


class TestBuildDatasetPhases(unittest.TestCase):

    def setUp(self):

        self.fixture = base.TestBuildDataset()

        self.addCleanup(
            self.fixture.doCleanups
        )

        self.fixture.setUp()

        f = self.fixture

        start = (
            f.start
            + timedelta(minutes=270)
        )

        self.run = replace(
            f.run,
            scenario="cpu_pressure",
            start_utc=start,
            end_utc=(
                start + timedelta(minutes=16)
            ),
        )

        self.snapshot = replace(
            f.snapshot,
            runs=[self.run],
        )

        self.record = {
            **f.record,
            "label": None,

            "phases": [
                self.phase(
                    "baseline",
                    0,
                    5,
                    30,
                ),
                self.phase(
                    "fault",
                    5,
                    10,
                    30,
                    start_second=30,
                ),
                self.phase(
                    "recovery",
                    10,
                    16,
                    0,
                    start_second=30,
                ),
            ],
        }

    def phase(
        self,
        name,
        start_min,
        end_min,
        end_second,
        start_second=0,
    ):

        start = self.run.start_utc

        return {
            "phase": name,

            "start_utc": (
                start + timedelta(
                    minutes=start_min,
                    seconds=start_second,
                )
            ).isoformat(),

            "end_utc": (
                start + timedelta(
                    minutes=end_min,
                    seconds=end_second,
                )
            ).isoformat(),
        }

    def load(self, version=2):

        self.fixture.write_approvals(
            [self.record],
            version=version,
        )

        return load_approvals(
            self.fixture.path,
            self.snapshot,
        )

    def test_v2_phased_approval(self):

        approval = self.load()[
            self.run.run_id
        ]

        self.assertIsNone(
            approval.label
        )

        self.assertEqual(
            [
                phase.phase
                for phase in approval.phases
            ],
            [
                "baseline",
                "fault",
                "recovery",
            ],
        )

        self.assertTrue(
            approval.config_hash_verified
        )

    def test_v2_whole_run_approval(self):

        self.record.pop("phases")

        self.record["label"] = "normal"

        self.assertEqual(
            self.load()[
                self.run.run_id
            ].label,
            "normal",
        )

    def test_v1_phase_rejected(self):

        with self.assertRaises(
            DatasetBuildError
        ):

            self.load(version=1)

    def test_empty_phases_rejected(self):

        self.record["phases"] = []

        with self.assertRaises(
            DatasetBuildError
        ):

            self.load()

    def test_label_with_phases_rejected(self):

        self.record["label"] = "anomaly"

        with self.assertRaises(
            DatasetBuildError
        ):

            self.load()

    def test_overlapping_phases_rejected(self):

        self.record["phases"][1][
            "start_utc"
        ] = self.run.start_utc.isoformat()

        with self.assertRaises(
            DatasetBuildError
        ):

            self.load()

    def test_phase_outside_run_rejected(self):

        self.record["phases"][-1][
            "end_utc"
        ] = (
            self.run.end_utc
            + timedelta(seconds=1)
        ).isoformat()

        with self.assertRaises(
            DatasetBuildError
        ):

            self.load()

    def test_invalid_phase_rejected(self):

        self.record["phases"][0][
            "phase"
        ] = "other"

        with self.assertRaises(
            DatasetBuildError
        ):

            self.load()

    def test_non_utc_phase_rejected(self):

        self.record["phases"][0][
            "start_utc"
        ] = "2026-12-20T16:30:00+01:00"

        with self.assertRaises(
            DatasetBuildError
        ):

            self.load()

    def test_reversed_phase_rejected(self):

        self.record["phases"][0][
            "end_utc"
        ] = self.run.start_utc.isoformat()

        with self.assertRaises(
            DatasetBuildError
        ):

            self.load()

    def test_phase_hash_mismatch_rejected(self):

        self.record["config_hash"] = "b" * 64

        with self.assertRaises(
            DatasetBuildError
        ):

            self.load()

    def test_provisional_phase_approval(self):

        self.record[
            "config_hash_verified"
        ] = False

        self.record[
            "config_hash"
        ] = None

        approval = self.load()[
            self.run.run_id
        ]

        self.assertFalse(
            approval.config_hash_verified
        )

    def test_phase_summary(self):

        features = [
            FeatureRecord(
                target_id=self.run.target_id,

                window_end=(
                    self.run.start_utc
                    + timedelta(minutes=m)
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
                    self.run.start_utc
                    + timedelta(
                        minutes=m,
                        seconds=18,
                    )
                ),
            )
            for m in (2, 6, 8, 12)
        ]

        self.snapshot = replace(
            self.snapshot,
            features=features,
        )

        result = prepare_dataset(
            self.snapshot,
            self.load(),
            self.fixture.config,
        )

        summary = summarize(
            self.snapshot,
            result,
            approval_count=1,
        )

        self.assertEqual(
            summary["partitions"]["test"][
                "phase_counts"
            ],
            {
                "baseline": 1,
                "fault": 1,
            },
        )

        self.assertEqual(
            summary["excluded_phase_counts"],
            {
                "recovery": 1,
                "transition": 1,
            },
        )

        self.assertEqual(
            summary["excluded_row_count"],
            2,
        )

        self.assertEqual(
            summary["total_rows"],
            2,
        )

        self.assertFalse(
            summary["ready_for_export"]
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
    def test_v2_cli_dry_run(
        self,
        connect,
        reader,
        exporter,
    ):

        self.load()

        reader.return_value.read_snapshot.return_value = (
            self.snapshot
        )

        arguments = (
            self.fixture.arguments
            + [
                "--approvals",
                str(self.fixture.path),
            ]
        )

        with redirect_stdout(StringIO()):

            exit_code = main(arguments)

        self.assertEqual(
            exit_code,
            0,
        )

        exporter.assert_not_called()


if __name__ == "__main__":
    unittest.main()
