
"""Tests for phase-aware ground-truth labeling."""

import unittest

from collections import Counter
from dataclasses import replace
from datetime import datetime

from data.datasets.run_importer import ExperimentRun

from data.datasets.window_labeler import (
    FeatureWindow,
    PhaseApproval,
    RunApproval,
    label_window,
    label_windows,
)


def utc(clock):
    return datetime.fromisoformat(
        f"2026-12-20T{clock}+00:00"
    )


class TestWindowLabelerPhases(unittest.TestCase):

    def setUp(self):
        self.run = ExperimentRun(
            run_id="f218e4a8-2b38-4ddf-8e9b-c5d876e758f9",
            target_id="s3.lab-api",
            scenario="cpu_pressure",
            start_utc=utc("20:21:43"),
            end_utc=utc("20:37:44"),
            expected_symptoms=[],
            status="done",
            config_hash=(
                "4eb77a4c05765451f7018be074e124b1b"
                "41af2b6a2c0c21ec555b4c1c0814ccb"
            ),
        )

        self.phases = (
            PhaseApproval(
                "baseline",
                utc("20:21:48"),
                utc("20:26:48"),
            ),
            PhaseApproval(
                "fault",
                utc("20:26:48"),
                utc("20:31:49"),
            ),
            PhaseApproval(
                "recovery",
                utc("20:31:49"),
                utc("20:36:49"),
            ),
        )

        self.approval = RunApproval(
            label=None,
            evidence_ref="M1-verified-cpu-experiment",
            config_hash_verified=True,
            phases=self.phases,
        )

    def window(self, clock):
        return FeatureWindow(
            "s3.lab-api",
            utc(clock),
            "valid",
        )

    def assign(
        self,
        clock,
        run=None,
        approval=None,
    ):
        run = self.run if run is None else run

        approval = (
            self.approval
            if approval is None
            else approval
        )

        return label_window(
            self.window(clock),
            [run],
            {run.run_id: approval},
        )

    def test_cpu_run_all_15_windows(self):

        windows = [
            self.window(f"20:{minute:02d}:00")
            for minute in range(23, 38)
        ]

        results = label_windows(
            windows,
            [self.run],
            {self.run.run_id: self.approval},
        )

        self.assertEqual(
            [r.phase for r in results],
            ["baseline"] * 4
            + ["transition"]
            + ["fault"] * 4
            + ["transition"]
            + ["recovery"] * 4
            + ["transition"],
        )

        self.assertEqual(
            Counter(r.label for r in results),
            Counter({
                "normal": 4,
                "anomaly": 4,
                None: 7,
            }),
        )

        self.assertEqual(
            Counter(r.status for r in results),
            Counter({
                "eligible": 8,
                "excluded": 7,
            }),
        )

        self.assertTrue(
            all(r.evidence_ref for r in results)
        )

    def test_recovery_is_excluded(self):

        result = self.assign("20:34:00")

        self.assertEqual(
            result.reason,
            "recovery_phase",
        )

        self.assertIsNone(result.label)

    def test_run_boundary_is_excluded(self):

        self.assertEqual(
            self.assign("20:22:00").reason,
            "partial_run_coverage",
        )

    def test_transition_is_excluded(self):

        result = self.assign("20:27:00")

        self.assertEqual(
            result.reason,
            "phase_transition",
        )

        self.assertIsNone(result.label)

    def test_unknown_hash_is_provisional(self):

        result = self.assign(
            "20:29:00",
            run=replace(
                self.run,
                config_hash="unknown",
            ),
        )

        self.assertEqual(
            result.status,
            "provisional",
        )

        self.assertEqual(
            result.phase,
            "fault",
        )

    def test_hash_not_verified_is_provisional(self):

        result = self.assign(
            "20:24:00",
            approval=replace(
                self.approval,
                config_hash_verified=False,
            ),
        )

        self.assertEqual(
            result.status,
            "provisional",
        )

    def test_overlapping_phases_rejected(self):

        with self.assertRaises(ValueError):
            replace(
                self.approval,
                phases=(
                    self.phases[0],
                    replace(
                        self.phases[1],
                        start_utc=utc("20:26:00"),
                    ),
                ),
            )

    def test_phase_outside_run_rejected(self):

        approval = replace(
            self.approval,
            phases=(
                replace(
                    self.phases[0],
                    start_utc=utc("20:20:00"),
                ),
            ),
        )

        with self.assertRaises(ValueError):
            self.assign(
                "20:24:00",
                approval=approval,
            )

    def test_invalid_phase_rejected(self):

        with self.assertRaises(ValueError):
            replace(
                self.phases[0],
                phase="other",
            )

    def test_naive_timestamp_rejected(self):

        with self.assertRaises(ValueError):
            replace(
                self.phases[0],
                start_utc=utc(
                    "20:21:48"
                ).replace(tzinfo=None),
            )

    def test_reverse_interval_rejected(self):

        with self.assertRaises(ValueError):
            replace(
                self.phases[0],
                end_utc=utc("20:21:00"),
            )

    def test_whole_run_label_and_phases_rejected(self):

        with self.assertRaises(ValueError):
            replace(
                self.approval,
                label="normal",
            )


if __name__ == "__main__":
    unittest.main()
