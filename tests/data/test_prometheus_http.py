import io
import unittest

from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from data.etl.prometheus_client import (
    PrometheusClient,
    PrometheusError,
)


START = 1797674400
END = 1797674460

QUERY = "avg_over_time(aiops:cpu_pct[1m])"

MODULE = "data.etl.prometheus_client"

FIXTURE = (
    Path(__file__).resolve().parents[2]
    / "contracts"
    / "fixtures"
    / "prom"
    / "cpu_avg.json"
)


def mock_response(body=None):

    response = MagicMock()

    response.__enter__.return_value = response

    response.read.return_value = (
        FIXTURE.read_bytes() if body is None else body
    )

    return response


def http_error(status):

    return HTTPError(
        url="http://localhost:9090",
        code=status,
        msg="Test HTTP error",
        hdrs=None,
        fp=io.BytesIO(b""),
    )


class TestPrometheusHTTP(unittest.TestCase):

    def setUp(self):

        clock = patch(
            f"{MODULE}.last_closed_window",
            return_value=END,
        )

        clock.start()
        self.addCleanup(clock.stop)

        self.client = PrometheusClient(
            base_url="http://localhost:9090",
            timeout_s=10,
            max_attempts=3,
        )

    def test_successful_query(self):

        with patch(
            f"{MODULE}.urlopen",
            return_value=mock_response(),
        ) as request:

            result = self.client.query_range(
                QUERY, START, END
            )

        self.assertEqual(
            result["s1.host"][START],
            25.5,
        )

        request.assert_called_once()

        args, kwargs = request.call_args

        url = urlsplit(args[0].full_url)
        params = parse_qs(url.query)

        self.assertEqual(url.path, "/api/v1/query_range")
        self.assertEqual(params["query"], [QUERY])
        self.assertEqual(params["step"], ["60"])
        self.assertEqual(params["start"], [str(START)])
        self.assertEqual(params["end"], [str(END)])
        self.assertEqual(kwargs["timeout"], 10)

    def test_retry_http_503(self):

        with patch(
            f"{MODULE}.urlopen",
            side_effect=[
                http_error(503),
                mock_response(),
            ],
        ) as request, patch(
            f"{MODULE}.time.sleep"
        ) as sleep:

            self.client.query_range(QUERY, START, END)

        self.assertEqual(request.call_count, 2)
        sleep.assert_called_once_with(1.0)

    def test_retry_timeout(self):

        with patch(
            f"{MODULE}.urlopen",
            side_effect=[
                TimeoutError("Timeout"),
                mock_response(),
            ],
        ) as request, patch(
            f"{MODULE}.time.sleep"
        ):

            self.client.query_range(QUERY, START, END)

        self.assertEqual(request.call_count, 2)

    def test_retry_exhausted(self):

        with patch(
            f"{MODULE}.urlopen",
            side_effect=TimeoutError("Timeout"),
        ) as request, patch(
            f"{MODULE}.time.sleep"
        ) as sleep:

            with self.assertRaises(PrometheusError):
                self.client.query_range(QUERY, START, END)

        self.assertEqual(request.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

        self.assertEqual(
            [call.args[0] for call in sleep.call_args_list],
            [1.0, 2.0],
        )

    def test_no_retry_http_400(self):

        with patch(
            f"{MODULE}.urlopen",
            side_effect=http_error(400),
        ) as request:

            with self.assertRaisesRegex(
                PrometheusError, "HTTP 400"
            ):
                self.client.query_range(QUERY, START, END)

        request.assert_called_once()

    def test_invalid_json(self):

        with patch(
            f"{MODULE}.urlopen",
            return_value=mock_response(b"invalid json"),
        ) as request:

            with self.assertRaises(PrometheusError):
                self.client.query_range(QUERY, START, END)

        request.assert_called_once()

    def test_unaligned_range(self):

        with self.assertRaises(ValueError):
            self.client.query_range(
                QUERY, START + 1, END
            )

    def test_future_window_rejected(self):

        with self.assertRaises(ValueError):
            self.client.query_range(
                QUERY, START, END + 60
            )

    def test_sample_outside_range(self):

        with patch(
            f"{MODULE}.urlopen",
            return_value=mock_response(),
        ):

            with self.assertRaisesRegex(
                PrometheusError, "outside requested"
            ):
                self.client.query_range(
                    QUERY, START, START
                )


if __name__ == "__main__":
    unittest.main()
