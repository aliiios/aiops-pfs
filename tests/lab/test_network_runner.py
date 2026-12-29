import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from data.datasets.run_importer import parse_run_directory
from lab.scenarios.network import run_local


class NetworkRunnerTests(unittest.TestCase):

    def test_successful_local_experiment(self):
        with TemporaryDirectory(dir="/tmp") as directory:
            run, code = run_local.run_local_experiment(
                Path(directory),
                baseline_s=1,
                fault_s=2,
                recovery_s=1,
                delay_ms=100,
            )

            self.assertEqual(code, 0)

            record = parse_run_directory(run)

            self.assertEqual(record.status, "done")
            self.assertEqual(record.target_id, "local.proxy")
            self.assertEqual(
                record.scenario,
                "network_degradation_local",
            )

            digest = hashlib.sha256(
                (run / "config.json").read_bytes()
            ).hexdigest()

            self.assertEqual(record.config_hash, digest)

            summary = json.loads(
                (run / "summary.json").read_text()
            )

            self.assertGreaterEqual(
                summary["fault_median_ms"]
                - summary["baseline_median_ms"],
                75,
            )

            events = [
                json.loads(line)
                for line in (
                    run / "timeline.ndjson"
                ).read_text().splitlines()
            ]

            self.assertEqual(
                events[-1]["event"],
                "cleanup_verified",
            )

    def test_fault_failure_recovery(self):
        original = run_local.observe_phase

        def fail_during_fault(run, name, gate, url, deadline):
            if name == "fault":
                raise RuntimeError("Simulated fault failure")

            return original(
                run, name, gate, url, deadline
            )

        with TemporaryDirectory(dir="/tmp") as directory:
            with patch.object(
                run_local,
                "observe_phase",
                side_effect=fail_during_fault,
            ):
                run, code = run_local.run_local_experiment(
                    Path(directory),
                    baseline_s=1,
                    fault_s=2,
                    recovery_s=1,
                    delay_ms=100,
                )

            self.assertNotEqual(code, 0)

            record = parse_run_directory(run)

            self.assertEqual(record.status, "aborted")

            events = [
                json.loads(line)
                for line in (
                    run / "timeline.ndjson"
                ).read_text().splitlines()
            ]

            self.assertEqual(
                events[-1]["event"],
                "cleanup_verified",
            )

    def test_unsafe_output_directory_rejected(self):
        with self.assertRaises(ValueError):
            run_local.run_local_experiment(
                Path("/tmp")
            )


if __name__ == "__main__":
    unittest.main()
