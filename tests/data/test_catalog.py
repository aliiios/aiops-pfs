import tempfile
import unittest
from pathlib import Path

import yaml

from data.etl.catalog import (
    DEFAULT_CATALOG,
    CatalogError,
    load_catalog,
)


class TestCatalog(unittest.TestCase):

    def setUp(self):
        self.catalog = load_catalog()

        self.raw = yaml.safe_load(
            DEFAULT_CATALOG.read_text()
        )

    def assert_invalid_catalog(self):

        with tempfile.TemporaryDirectory() as directory:

            path = Path(directory) / "invalid.yml"

            path.write_text(
                yaml.safe_dump(self.raw),
                encoding="utf-8",
            )

            with self.assertRaises(CatalogError):
                load_catalog(path)

    def test_catalog_loaded(self):

        self.assertEqual(
            self.catalog.schema_version, 1
        )

        self.assertEqual(len(self.catalog.targets), 4)
        self.assertEqual(len(self.catalog.metrics), 10)
        self.assertEqual(len(self.catalog.profiles), 2)

    def test_host_profile(self):

        metrics = self.catalog.required_metrics_for(
            "s3.host"
        )

        self.assertEqual(len(metrics), 7)
        self.assertIn("disk_pct", metrics)
        self.assertIn("uptime_s", metrics)
        self.assertNotIn("availability", metrics)

    def test_application_profile(self):

        metrics = self.catalog.required_metrics_for(
            "s3.lab-api"
        )

        self.assertEqual(len(metrics), 5)
        self.assertIn("availability", metrics)
        self.assertIn("latency_ms", metrics)
        self.assertNotIn("disk_pct", metrics)

    def test_aggregation_methods(self):

        self.assertEqual(
            self.catalog.metrics["cpu_pct"].aggregation,
            "average",
        )

        self.assertEqual(
            self.catalog.metrics["availability"].aggregation,
            "minimum",
        )

    def test_invalid_schema_version(self):

        self.raw["schema_version"] = 2

        self.assert_invalid_catalog()

    def test_invalid_aggregation(self):

        self.raw["aggregation"]["window_s"] = 30

        self.assert_invalid_catalog()

    def test_duplicate_target(self):

        self.raw["targets"].append(
            self.raw["targets"][0].copy()
        )

        self.assert_invalid_catalog()

    def test_unknown_target_profile(self):

        self.raw["targets"][0]["metric_profile"] = (
            "unknown"
        )

        self.assert_invalid_catalog()

    def test_unknown_profile_metric(self):

        self.raw["metric_profiles"]["host"][
            "required_metrics"
        ].append("unknown_metric")

        self.assert_invalid_catalog()


if __name__ == "__main__":
    unittest.main()
