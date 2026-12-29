"""Bounded HTTP latency injection for an isolated lab proxy."""

from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import BoundedSemaphore, Lock
import time


MAX_DELAY_MS = 500
MAX_DURATION_S = 600
MAX_RESPONSE_BYTES = 65536
MAX_CONNECTIONS = 8

ALLOWED_PATHS = frozenset({"/", "/health"})

CLOUDLAB_LISTENER = ("10.10.1.3", 18081)
CLOUDLAB_UPSTREAM = ("10.10.1.3", 8081)
CLOUDLAB_CLIENT_IP = "10.10.1.1"
CLOUDLAB_PATHS = frozenset({"/health"})


class FaultGate:
    """One-shot, automatically expiring latency injection."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = Lock()
        self.started_at = None
        self.deadline = None
        self.delay_ms = 0

    def arm(self, delay_ms, duration_s):
        if type(delay_ms) is not int or not 1 <= delay_ms <= MAX_DELAY_MS:
            raise ValueError("Delay outside permitted bounds")

        if type(duration_s) is not int or not 1 <= duration_s <= MAX_DURATION_S:
            raise ValueError("Duration outside permitted bounds")

        with self.lock:
            if self.started_at is not None:
                raise RuntimeError("Fault already armed")

            self.started_at = self.clock()
            self.deadline = self.started_at + duration_s
            self.delay_ms = delay_ms

    def cancel(self):
        """End active injection without permitting another arm."""
        with self.lock:
            now = self.clock()

            if self.started_at is None:
                self.started_at = now
                self.deadline = now
            else:
                self.deadline = min(self.deadline, now)

    def snapshot(self):
        with self.lock:
            if self.started_at is None:
                return "baseline", 0

            if self.clock() < self.deadline:
                return "fault", self.delay_ms

            return "recovery", 0


class LabProxyHandler(BaseHTTPRequestHandler):
    """Forward only approved lab application GET routes."""

    def do_GET(self):
        if self.path not in self.server.allowed_paths:
            self.send_error(404)
            return

        _, delay_ms = self.server.gate.snapshot()

        if delay_ms:
            self.server.sleeper(delay_ms / 1000)

        connection = HTTPConnection(
            self.server.upstream_host,
            self.server.upstream_port,
            timeout=2,
        )

        try:
            connection.request("GET", self.path)

            response = connection.getresponse()
            payload = response.read(MAX_RESPONSE_BYTES + 1)

            if len(payload) > MAX_RESPONSE_BYTES:
                self.send_error(502, "Upstream response too large")
                return

            self.send_response(response.status)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        except (OSError, HTTPException):
            self.close_connection = True

        finally:
            connection.close()

    def log_message(self, *_args):
        pass


class LabProxy(ThreadingHTTPServer):
    """Resource-bounded proxy with a fixed trusted upstream."""

    daemon_threads = True
    request_queue_size = MAX_CONNECTIONS

    def __init__(
        self,
        address,
        *,
        upstream_host,
        upstream_port,
        gate,
        sleeper=time.sleep,
        cloudlab=False,
    ):
        if type(cloudlab) is not bool:
            raise ValueError("Invalid CloudLab mode")

        if cloudlab:
            if address != CLOUDLAB_LISTENER:
                raise ValueError("Unapproved CloudLab listener")

            if (upstream_host, upstream_port) != CLOUDLAB_UPSTREAM:
                raise ValueError("Unapproved CloudLab upstream")

            self.allowed_client_ip = CLOUDLAB_CLIENT_IP
            self.allowed_paths = CLOUDLAB_PATHS

        else:
            if address[0] != "127.0.0.1":
                raise ValueError("Local-only listener required")

            if upstream_host not in {"127.0.0.1", "lab-api"}:
                raise ValueError("Unapproved upstream")

            if upstream_host == "lab-api" and upstream_port != 8080:
                raise ValueError("Unapproved lab upstream port")

            self.allowed_client_ip = None
            self.allowed_paths = ALLOWED_PATHS

        self.upstream_host = upstream_host
        self.upstream_port = upstream_port
        self.gate = gate
        self.sleeper = sleeper
        self.slots = BoundedSemaphore(MAX_CONNECTIONS)

        super().__init__(address, LabProxyHandler)

    def verify_request(self, request, client_address):
        return (
            self.allowed_client_ip is None
            or client_address[0] == self.allowed_client_ip
        )

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(3)
        return connection, address

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return

        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()
