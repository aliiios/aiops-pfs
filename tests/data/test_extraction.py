import unittest

from unittest.mock import Mock

from data.etl.catalog import load_catalog

from data.etl.extraction import extract_feature_batch

from data.etl.prometheus_client import PrometheusError


END = 1797674460


class TestExtraction(unittest.TestCase):

    def setUp(self):

        self.catalog = load_catalog()
        self.client = Mock()

    def test_valid_batch(self):

        def query_raw_range(metric_name, start, end):

            return {
                target_id: {
                    end - 45: 1.0,
                    end - 30: 1.0,
                    end - 15: 1.0,
                    end: 1.0,
                }
                for target_id in self.catalog.targets
            }

        self.client.query_raw_range.side_effect = (
            query_raw_range
        )

        rows = extract_feature_batch(
            self.client,
            self.catalog,
            END,
            END,
        )

        self.assertEqual(len(rows), 4)

        self.assertTrue(
            all(row["quality"] == "valid" for row in rows)
        )

        self.assertEqual(
            self.client.query_raw_range.call_count,
            10,
        )

    def test_missing_batch(self):

        self.client.query_raw_range.return_value = {}

        rows = extract_feature_batch(
            self.client,
            self.catalog,
            END - 240,
            END,
        )

        self.assertEqual(len(rows), 20)

        self.assertTrue(
            all(row["quality"] == "missing" for row in rows)
        )

    def test_prometheus_failure(self):

        self.client.query_raw_range.side_effect = (
            PrometheusError("Timeout")
        )

        with self.assertRaises(PrometheusError):

            extract_feature_batch(
                self.client,
                self.catalog,
                END,
                END,
            )

    def test_unknown_target(self):

        self.client.query_raw_range.return_value = {
            "unknown.target": {END: 1.0}
        }

        with self.assertRaises(PrometheusError):

            extract_feature_batch(
                self.client,
                self.catalog,
                END,
                END,
            )


if __name__ == "__main__":
    unittest.main()
