import unittest

from data.etl.catalog import load_catalog

from data.etl.normalization import (
    NormalizationError,
    build_feature_window,
)


END = 1797674460


class TestNormalization(unittest.TestCase):

    def setUp(self):
        self.catalog = load_catalog()

    def valid_samples(self, target_id="s3.host"):

        return {
            name: {
                END - 45: 1.0,
                END - 30: 1.0,
                END - 15: 1.0,
                END: 1.0,
            }
            for name in (
                self.catalog.required_metrics_for(
                    target_id
                )
            )
        }

    def build(self, samples, target_id="s3.host"):

        return build_feature_window(
            self.catalog,
            target_id,
            END,
            samples,
        )

    def test_valid_host(self):

        row = self.build(self.valid_samples())

        self.assertEqual(row["quality"], "valid")
        self.assertEqual(row["cpu_pct"], 1.0)
        self.assertEqual(row["counts"]["cpu_pct"], 4)
        self.assertEqual(len(row["counts"]), 7)

    def test_partial_window(self):

        samples = self.valid_samples()

        samples["cpu_pct"] = {
            END - 15: 20.0,
            END: 30.0,
        }

        row = self.build(samples)

        self.assertEqual(row["quality"], "partial")
        self.assertEqual(row["cpu_pct"], 25.0)
        self.assertEqual(row["counts"]["cpu_pct"], 2)

    def test_missing_window(self):

        row = self.build({})

        self.assertEqual(row["quality"], "missing")
        self.assertIsNone(row["cpu_pct"])

        self.assertTrue(
            all(
                count == 0
                for count in row["counts"].values()
            )
        )

    def test_zero_is_preserved(self):

        samples = self.valid_samples()

        samples["cpu_pct"] = {
            END - 45: 0.0,
            END - 30: 0.0,
            END - 15: 0.0,
            END: 0.0,
        }

        row = self.build(samples)

        self.assertEqual(row["cpu_pct"], 0.0)
        self.assertEqual(row["quality"], "valid")

    def test_non_finite_values(self):

        samples = self.valid_samples()

        samples["cpu_pct"] = {
            END - 45: float("nan"),
            END - 30: float("inf"),
            END - 15: 20.0,
            END: 40.0,
        }

        row = self.build(samples)

        self.assertEqual(row["cpu_pct"], 30.0)
        self.assertEqual(row["counts"]["cpu_pct"], 2)
        self.assertEqual(row["quality"], "partial")

    def test_invalid_percentages(self):

        samples = self.valid_samples()

        samples["cpu_pct"] = {
            END - 45: -10.0,
            END - 30: 150.0,
            END - 15: 40.0,
            END: 50.0,
        }

        row = self.build(samples)

        self.assertEqual(row["cpu_pct"], 45.0)
        self.assertEqual(row["counts"]["cpu_pct"], 2)
        self.assertEqual(row["quality"], "partial")

    def test_availability_minimum(self):

        samples = self.valid_samples("s3.lab-api")

        samples["availability"] = {
            END - 45: 1.0,
            END - 30: 1.0,
            END - 15: 0.0,
            END: 1.0,
        }

        row = self.build(samples, "s3.lab-api")

        self.assertEqual(row["availability"], 0)
        self.assertIs(type(row["availability"]), int)

        self.assertEqual(
            row["counts"]["availability"], 4
        )

        self.assertEqual(row["quality"], "valid")

    def test_window_boundaries(self):

        samples = self.valid_samples()

        samples["cpu_pct"][END - 60] = 90.0
        samples["cpu_pct"][END + 1] = 90.0

        row = self.build(samples)

        self.assertEqual(row["cpu_pct"], 1.0)
        self.assertEqual(row["counts"]["cpu_pct"], 4)

    def test_non_applicable_metrics(self):

        samples = self.valid_samples()

        samples["availability"] = {END: 1.0}

        row = self.build(samples)

        self.assertIsNone(row["availability"])
        self.assertIsNone(row["latency_ms"])
        self.assertNotIn("availability", row["counts"])

    def test_three_samples_meet_minimum_quality_threshold(self):

        samples = self.valid_samples()

        samples["cpu_pct"] = {
            END - 30: 10.0,
            END - 15: 20.0,
            END: 30.0,
        }

        row = self.build(samples)

        self.assertEqual(row["quality"], "valid")
        self.assertEqual(row["cpu_pct"], 20.0)
        self.assertEqual(row["counts"]["cpu_pct"], 3)

    def test_five_samples_are_aggregated_without_failure(self):

        samples = self.valid_samples()

        samples["cpu_pct"][END - 50] = 21.0

        with self.assertLogs(
            "data.etl.normalization", level="WARNING"
        ):
            row = self.build(samples)

        self.assertEqual(row["quality"], "valid")
        self.assertEqual(row["cpu_pct"], 5.0)
        self.assertEqual(row["counts"]["cpu_pct"], 4)

    def test_unaligned_window(self):

        with self.assertRaises(NormalizationError):

            build_feature_window(
                self.catalog,
                "s3.host",
                END + 1,
                {},
            )


if __name__ == "__main__":
    unittest.main()
