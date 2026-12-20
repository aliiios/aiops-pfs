import json
import unittest
from datetime import datetime
from pathlib import Path

from data.etl.prometheus_client import (
    PrometheusError,
    last_closed_window,
    parse_matrix,
)


FIXTURES = (
    Path(__file__).resolve().parents[2]
    / "contracts"
    / "fixtures"
    / "prom"
)


class TestPrometheusClient(unittest.TestCase):

    def test_cpu_average_fixture(self):
        payload = json.loads(
            (FIXTURES / "cpu_avg.json").read_text()
        )

        result = parse_matrix(payload)

        self.assertEqual(result["s1.host"][1797674400], 25.5)
        self.assertEqual(result["s2.host"][1797674460], 65.0)

    def test_cpu_counts_fixture(self):
        payload = json.loads(
            (FIXTURES / "cpu_counts.json").read_text()
        )

        result = parse_matrix(payload)

        self.assertEqual(result["s1.host"][1797674400], 4)
        self.assertEqual(result["s2.host"][1797674460], 2)

    def test_missing_sample(self):
        payload = json.loads(
            (FIXTURES / "cpu_avg.json").read_text()
        )

        result = parse_matrix(payload)

        self.assertNotIn(
            1797674460,
            result["s3.host"],
        )

    def test_non_finite_values(self):
        payload = {
            "status": "success",
            "data": {
                "resultType": "matrix",
                "result": [{
                    "metric": {"target_id": "s3.host"},
                    "values": [
                        [1797674400, "NaN"],
                        [1797674460, "+Inf"],
                        [1797674520, "-Inf"],
                        [1797674580, "0"],
                    ],
                }],
            },
        }

        result = parse_matrix(payload)["s3.host"]

        self.assertIsNone(result[1797674400])
        self.assertIsNone(result[1797674460])
        self.assertIsNone(result[1797674520])
        self.assertEqual(result[1797674580], 0.0)

    def test_error_response(self):
        with self.assertRaises(PrometheusError):
            parse_matrix({
                "status": "error",
                "error": "query timeout",
            })

    def test_invalid_result_type(self):
        with self.assertRaises(PrometheusError):
            parse_matrix({
                "status": "success",
                "data": {
                    "resultType": "vector",
                    "result": [],
                },
            })

    def test_empty_matrix(self):
        result = parse_matrix({
            "status": "success",
            "data": {
                "resultType": "matrix",
                "result": [],
            },
        })

        self.assertEqual(result, {})

    def test_window_before_grace_period(self):
        now = datetime.fromisoformat(
            "2026-12-19T18:00:14+00:00"
        )

        expected = int(datetime.fromisoformat(
            "2026-12-19T17:59:00+00:00"
        ).timestamp())

        self.assertEqual(last_closed_window(now), expected)

    def test_window_after_grace_period(self):
        now = datetime.fromisoformat(
            "2026-12-19T18:00:15+00:00"
        )

        expected = int(datetime.fromisoformat(
            "2026-12-19T18:00:00+00:00"
        ).timestamp())

        self.assertEqual(last_closed_window(now), expected)


if __name__ == "__main__":
    unittest.main()
