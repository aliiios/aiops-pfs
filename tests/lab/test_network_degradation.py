"""Local network degradation tests without CloudLab access."""

from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from unittest import TestCase
from unittest.mock import Mock
from urllib.error import HTTPError
from urllib.request import urlopen

from lab.scenarios.network.proxy import (
    FaultGate,
    LabProxy,
)


class FaultGateTests(TestCase):

    def test_initial_baseline(self):
        gate = FaultGate()
        self.assertEqual(gate.snapshot(), ("baseline", 0))

    def test_fault_and_automatic_recovery(self):
        now = [100.0]

        gate = FaultGate(clock=lambda: now[0])

        gate.arm(250, 300)

        self.assertEqual(gate.snapshot(), ("fault", 250))

        now[0] = 399.9

        self.assertEqual(gate.snapshot(), ("fault", 250))

        now[0] = 400.0

        self.assertEqual(gate.snapshot(), ("recovery", 0))

        now[0] = 1000.0

        self.assertEqual(gate.snapshot(), ("recovery", 0))

    def test_invalid_fault_parameters(self):
        for delay, duration in (
            (0, 300),
            (501, 300),
            (250, 0),
            (250, 301),
            (True, 300),
            (250, True),
        ):
            with self.subTest(delay=delay, duration=duration):
                with self.assertRaises(ValueError):
                    FaultGate().arm(delay, duration)

    def test_fault_cannot_be_rearmed(self):
        gate = FaultGate()
        gate.arm(250, 300)

        with self.assertRaises(RuntimeError):
            gate.arm(100, 60)


class FakeLabAPI(BaseHTTPRequestHandler):

    def do_GET(self):
        payload = b"healthy"

        self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_args):
        pass


class ProxyTests(TestCase):

    def setUp(self):
        self.now = [100.0]
        self.sleep = Mock()

        self.gate = FaultGate(clock=lambda: self.now[0])

        self.upstream = HTTPServer(
            ("127.0.0.1", 0), FakeLabAPI
        )

        self.upstream_thread = Thread(
            target=self.upstream.serve_forever,
            daemon=True,
        )

        self.upstream_thread.start()

        self.proxy = LabProxy(
            ("127.0.0.1", 0),
            upstream_host="127.0.0.1",
            upstream_port=self.upstream.server_port,
            gate=self.gate,
            sleeper=self.sleep,
        )

        self.proxy_thread = Thread(
            target=self.proxy.serve_forever,
            daemon=True,
        )

        self.proxy_thread.start()

        self.base = (
            f"http://127.0.0.1:{self.proxy.server_port}"
        )

    def tearDown(self):
        self.proxy.shutdown()
        self.proxy.server_close()

        self.upstream.shutdown()
        self.upstream.server_close()

        self.proxy_thread.join(timeout=2)
        self.upstream_thread.join(timeout=2)

    def test_baseline_forwarding(self):
        with urlopen(self.base + "/health", timeout=3) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.read(), b"healthy")

        self.sleep.assert_not_called()

    def test_fault_forwarding(self):
        self.gate.arm(250, 300)

        with urlopen(self.base + "/health", timeout=3) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.read(), b"healthy")

        self.sleep.assert_called_once_with(0.25)

    def test_recovery_removes_latency(self):
        self.gate.arm(250, 300)

        self.now[0] = 400.0

        with urlopen(self.base + "/health", timeout=3) as response:
            self.assertEqual(response.status, 200)

        self.sleep.assert_not_called()

    def test_nonapproved_route_rejected(self):
        with self.assertRaises(HTTPError) as exc:
            urlopen(self.base + "/metrics", timeout=3)

        self.assertEqual(exc.exception.code, 404)
        exc.exception.close()
        self.sleep.assert_not_called()

    def test_nonapproved_upstream_rejected(self):
        with self.assertRaises(ValueError):
            LabProxy(
                ("127.0.0.1", 0),
                upstream_host="example.com",
                upstream_port=80,
                gate=self.gate,
            )

    def test_external_binding_rejected(self):
        with self.assertRaises(ValueError):
            LabProxy(
                ("0.0.0.0", 0),
                upstream_host="127.0.0.1",
                upstream_port=8080,
                gate=self.gate,
            )
