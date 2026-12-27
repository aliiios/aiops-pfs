"""Regression tests: more than 4 samples in one 60 s window."""

import unittest

from data.etl.catalog import load_catalog
from data.etl.extraction import extract_feature_batch
from data.etl.normalization import build_feature_window
from ml.src.input_validation import validate_feature_window


END = 1797674460

# Five evaluations inside (END - 60, END], one shifted by 1 ms.
JITTERED = (END - 59.999, END - 45, END - 30, END - 15, END)


class JitteredPrometheus:
    """Return five samples per window for every target."""

    def query_raw_range(self, metric_name, start, end):

        samples = {timestamp: 1.0 for timestamp in JITTERED}

        return {
            target_id: dict(samples)
            for target_id in load_catalog().targets
        }


class TestExtraSamples(unittest.TestCase):

    def setUp(self):
        self.catalog = load_catalog()

    def build(self, target_id, **overrides):

        samples = {
            name: {timestamp: 1.0 for timestamp in JITTERED}
            for name in self.catalog.required_metrics_for(target_id)
        }
        samples.update(overrides)

        return build_feature_window(
            self.catalog, target_id, END, samples
        )

    def test_counts_are_capped(self):

        with self.assertLogs(
            "data.etl.normalization", level="WARNING"
        ):
            row = self.build("s1.host")

        self.assertEqual(set(row["counts"].values()), {4})
        self.assertEqual(row["quality"], "valid")

    def test_extra_failed_probe_is_not_dropped(self):

        # The oldest of the five probes failed.
        availability = {timestamp: 1.0 for timestamp in JITTERED}
        availability[END - 59.999] = 0.0

        with self.assertLogs(
            "data.etl.normalization", level="WARNING"
        ):
            row = self.build("s3.lab-api", availability=availability)

        self.assertEqual(row["availability"], 0)

    def test_row_is_accepted_by_m3_contract(self):

        with self.assertLogs(
            "data.etl.normalization", level="WARNING"
        ):
            for target_id in self.catalog.targets:

                window = validate_feature_window(
                    self.build(target_id)
                )

                self.assertEqual(window.quality, "valid")

    def test_full_batch_does_not_fail(self):

        with self.assertLogs(
            "data.etl.normalization", level="WARNING"
        ):
            rows = extract_feature_batch(
                JitteredPrometheus(), self.catalog, END, END
            )

        self.assertEqual(len(rows), len(self.catalog.targets))
        self.assertTrue(
            all(row["quality"] == "valid" for row in rows)
        )


if __name__ == "__main__":
    unittest.main()
