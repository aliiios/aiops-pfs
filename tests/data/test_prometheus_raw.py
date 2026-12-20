import json
import unittest

from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

from data.etl.prometheus_client import (
    PrometheusClient,
    PrometheusError,
)


MODULE = "data.etl.prometheus_client"

END = 1797674460


class TestPrometheusRaw(unittest.TestCase):

    def setUp(self):

        self.client = PrometheusClient(
            "http://localhost:9090"
        )

        clock = patch(
            f"{MODULE}.last_closed_window",
            return_value=END,
        )

        clock.start()
        self.addCleanup(clock.stop)

    def response(self, samples):

        payload = {
            "status": "success",
            "data": {
                "resultType": "matrix",
                "result": [{
                    "metric": {
                        "target_id": "s3.host"
                    },
                    "values": samples,
                }],
            },
        }

        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = (
            json.dumps(payload).encode()
        )

        return response

    def test_raw_samples(self):

        timestamp = END - 14.5

        with patch(
            f"{MODULE}.urlopen",
            return_value=self.response([
                [timestamp, "25.5"],
                [END, "NaN"],
            ]),
        ) as request:

            result = self.client.query_raw_range(
                "aiops:cpu_pct",
                END - 60,
                END,
            )

        self.assertEqual(
            result["s3.host"][timestamp], 25.5
        )

        self.assertIsNone(
            result["s3.host"][END]
        )

        args, _ = request.call_args

        url = urlsplit(args[0].full_url)
        params = parse_qs(url.query)

        self.assertEqual(url.path, "/api/v1/query")

        self.assertEqual(
            params["query"],
            ["aiops:cpu_pct[60s]"],
        )

        self.assertEqual(params["time"], [str(END)])

    def test_excluded_left_boundary(self):

        with patch(
            f"{MODULE}.urlopen",
            return_value=self.response([
                [END - 60, "25.5"],
            ]),
        ):

            with self.assertRaises(PrometheusError):

                self.client.query_raw_range(
                    "aiops:cpu_pct",
                    END - 60,
                    END,
                )

    def test_batch_limit(self):

        with self.assertRaises(ValueError):

            self.client.query_raw_range(
                "aiops:cpu_pct",
                END - 3660,
                END,
            )

    def test_invalid_metric_name(self):

        with self.assertRaises(ValueError):

            self.client.query_raw_range(
                "invalid metric",
                END - 60,
                END,
            )


if __name__ == "__main__":
    unittest.main()
