import json
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time
import unittest
from uuid import uuid4

from lab.scenarios.network.control import request, serve
from lab.scenarios.network.proxy import LabProxy


class NetworkControlTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()

        root = Path(self.temp.name)

        self.sock = root / "control.sock"
        self.journal = root / "control.ndjson"
        self.run_id = str(uuid4())
        self.errors = []
        self.stop_event = Event()

        def run():
            try:
                serve(
                    self.run_id,
                    self.sock,
                    self.journal,
                    10,
                    proxy_factory=lambda gate: LabProxy(
                        ("127.0.0.1", 0),
                        upstream_host="127.0.0.1",
                        upstream_port=1,
                        gate=gate,
                    ),
                    should_stop=self.stop_event.is_set,
                )
            except Exception as exc:
                self.errors.append(exc)

        self.thread = Thread(target=run, daemon=True)
        self.thread.start()

        deadline = time.monotonic() + 3

        while time.monotonic() < deadline:
            if self.sock.exists():
                try:
                    if self.call("status")["ok"]:
                        return
                except OSError:
                    pass

            time.sleep(0.02)

        self.tearDown()
        self.fail("Controller not ready")

    def tearDown(self):
        self.stop_event.set()
        self.thread.join(4)
        self.temp.cleanup()

        self.assertFalse(self.thread.is_alive())
        self.assertEqual(self.errors, [])

    def call(self, command, **extra):
        return request(self.sock, {
            "run_id": self.run_id,
            "command": command,
            **extra,
        })

    def test_full_lifecycle(self):
        self.assertEqual(
            self.call("status")["phase"],
            "baseline",
        )

        armed = self.call(
            "arm",
            delay_ms=250,
            duration_s=1,
        )

        self.assertTrue(armed["ok"])
        self.assertEqual(armed["phase"], "fault")

        self.assertFalse(
            self.call(
                "arm", delay_ms=250, duration_s=1
            )["ok"]
        )

        deadline = time.monotonic() + 3

        while time.monotonic() < deadline:
            if self.call("status")["phase"] == "recovery":
                break

            time.sleep(0.05)

        self.assertEqual(
            self.call("status")["phase"],
            "recovery",
        )

        self.assertTrue(self.call("stop")["stopping"])

        self.thread.join(3)

        self.assertFalse(self.sock.exists())

        events = [
            json.loads(line)
            for line in self.journal.read_text().splitlines()
        ]

        self.assertEqual(
            events[-1]["event"],
            "controller_stopped",
        )

        self.assertEqual(
            self.journal.stat().st_mode & 0o777,
            0o600,
        )

    def test_cancel_prevents_arm(self):
        self.assertEqual(
            self.call("cancel")["phase"],
            "recovery",
        )

        self.assertFalse(
            self.call(
                "arm", delay_ms=250, duration_s=1
            )["ok"]
        )

    def test_wrong_uuid_and_invalid_parameters(self):
        result = request(self.sock, {
            "run_id": str(uuid4()),
            "command": "arm",
            "delay_ms": 250,
            "duration_s": 1,
        })

        self.assertFalse(result["ok"])

        self.assertFalse(
            self.call(
                "arm", delay_ms=501, duration_s=1
            )["ok"]
        )

        self.assertFalse(
            self.call(
                "arm", delay_ms=250, duration_s=600
            )["ok"]
        )

        self.assertFalse(self.call("unknown")["ok"])

        self.assertEqual(
            self.call("status")["phase"],
            "baseline",
        )

    def test_malformed_message_does_not_arm(self):
        with socket.socket(
            socket.AF_UNIX, socket.SOCK_STREAM
        ) as client:
            client.connect(str(self.sock))
            client.sendall(b"not-json\n")

        self.assertEqual(
            self.call("status")["phase"],
            "baseline",
        )


if __name__ == "__main__":
    unittest.main()
