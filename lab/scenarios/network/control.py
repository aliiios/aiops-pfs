"""Local, one-run control plane for the CloudLab proxy."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import signal
import socket
import stat
import struct
from threading import Thread
import time
from uuid import UUID

from lab.scenarios.network.proxy import (
    CLOUDLAB_LISTENER,
    CLOUDLAB_UPSTREAM,
    FaultGate,
    LabProxy,
    MAX_DURATION_S,
)

MAX_SESSION_S = 2400
MAX_FRAME = 4096


def validate_uuid(value):
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ValueError("Canonical run UUID required")


def private_path(path):
    path = Path(path)
    parent = path.parent
    info = parent.stat()

    if (
        not path.is_absolute()
        or parent.resolve(strict=True) != parent
        or not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_mode & 0o077
    ):
        raise ValueError("Private service-owned parent required")

    return path


def frame(sock, value):
    data = (json.dumps(value) + "\n").encode()

    if len(data) > MAX_FRAME:
        raise ValueError("Oversized control frame")

    sock.sendall(data)


def receive(sock):
    end = time.monotonic() + 2
    data = bytearray()

    while len(data) < MAX_FRAME:
        remaining = end - time.monotonic()

        if remaining <= 0:
            raise TimeoutError("Control frame timeout")

        sock.settimeout(remaining)

        part = sock.recv(min(1024, MAX_FRAME - len(data)))

        if not part:
            raise ValueError("Incomplete control frame")

        data.extend(part)

        if b"\n" in data:
            line, extra = data.split(b"\n", 1)

            if extra:
                raise ValueError("Only one request per connection")

            return json.loads(line)

    raise ValueError("Oversized control frame")


class Session:
    def __init__(self, run_id, gate, journal, session_s):
        validate_uuid(run_id)

        if type(session_s) is not int or not 1 <= session_s <= MAX_SESSION_S:
            raise ValueError("Invalid session duration")

        self.run_id = run_id
        self.gate = gate
        self.journal = journal
        self.deadline = time.monotonic() + session_s
        self.stopping = False
        self.last_phase = None

    def event(self, name, **extra):
        self.journal.write(json.dumps({
            "run_id": self.run_id,
            "event": name,
            "observed_utc": datetime.now(timezone.utc).isoformat(),
            "monotonic_s": time.monotonic(),
            **extra,
        }) + "\n")

        self.journal.flush()
        os.fsync(self.journal.fileno())

    def status(self):
        phase, delay = self.gate.snapshot()

        return {
            "run_id": self.run_id,
            "phase": phase,
            "delay_ms": delay,
            "fault_deadline_monotonic": self.gate.deadline,
            "session_remaining_s": max(
                0, self.deadline - time.monotonic()
            ),
            "stopping": self.stopping,
        }

    def observe(self):
        state = self.status()

        if state["phase"] != self.last_phase:
            self.event("phase_observed", state=state)
            self.last_phase = state["phase"]

    def dispatch(self, request):
        if (
            not isinstance(request, dict)
            or request.get("run_id") != self.run_id
        ):
            raise ValueError("Run UUID mismatch")

        op = request.get("command")
        keys = {"command", "run_id"}

        if op == "arm":
            keys |= {"delay_ms", "duration_s"}

        if set(request) != keys:
            raise ValueError("Invalid control fields")

        if op == "arm":
            duration = request["duration_s"]

            if (
                type(duration) is not int
                or not 1 <= duration <= MAX_DURATION_S
                or time.monotonic() + duration >= self.deadline
                or self.stopping
            ):
                raise ValueError("Fault exceeds session bounds")

            self.gate.arm(request["delay_ms"], duration)

            self.event(
                "fault_armed",
                duration_s=duration,
                state=self.status(),
            )

        elif op in ("cancel", "stop"):
            self.gate.cancel()
            self.stopping = op == "stop"
            self.event(op + "_requested", state=self.status())

        elif op != "status":
            raise ValueError("Unknown command")

        self.observe()

        return {"ok": True, **self.status()}


def cloudlab_proxy(gate):
    return LabProxy(
        CLOUDLAB_LISTENER,
        upstream_host=CLOUDLAB_UPSTREAM[0],
        upstream_port=CLOUDLAB_UPSTREAM[1],
        gate=gate,
        cloudlab=True,
    )


def serve(
    run_id,
    socket_path,
    journal_path,
    session_s=MAX_SESSION_S,
    *,
    proxy_factory=cloudlab_proxy,
    should_stop=lambda: False,
):
    validate_uuid(run_id)

    if type(session_s) is not int or not 1 <= session_s <= MAX_SESSION_S:
        raise ValueError("Invalid session duration")

    socket_path = private_path(socket_path)
    journal_path = private_path(journal_path)

    if socket_path == journal_path:
        raise ValueError("Separate socket and journal required")

    fd = os.open(
        journal_path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
        0o600,
    )

    with os.fdopen(fd, "w", encoding="utf-8") as journal:
        gate = FaultGate()
        session = Session(run_id, gate, journal, session_s)

        proxy = None
        thread = None
        owned_inode = None

        listener = socket.socket(
            socket.AF_UNIX, socket.SOCK_STREAM
        )

        try:
            listener.bind(str(socket_path))
            owned_inode = socket_path.lstat().st_ino

            socket_path.chmod(0o600)
            listener.listen(4)
            listener.settimeout(0.2)

            proxy = proxy_factory(gate)

            thread = Thread(
                target=proxy.serve_forever,
                kwargs={"poll_interval": 0.1},
                daemon=True,
            )

            thread.start()

            session.event(
                "controller_started",
                listener=proxy.server_address,
            )

            session.observe()

            while (
                not session.stopping
                and not should_stop()
                and time.monotonic() < session.deadline
            ):
                if not thread.is_alive():
                    raise RuntimeError("Proxy thread stopped")

                session.observe()

                try:
                    connection, _ = listener.accept()
                except TimeoutError:
                    continue

                with connection:
                    credentials = connection.getsockopt(
                        socket.SOL_SOCKET,
                        socket.SO_PEERCRED,
                        struct.calcsize("3i"),
                    )

                    _, uid, _ = struct.unpack("3i", credentials)

                    if uid != os.geteuid():
                        continue

                    try:
                        message = receive(connection)
                    except (ValueError, OSError):
                        continue

                    try:
                        response = session.dispatch(message)
                    except (ValueError, RuntimeError) as exc:
                        response = {
                            "ok": False,
                            "error": str(exc),
                        }

                    connection.settimeout(1)

                    try:
                        frame(connection, response)
                    except OSError:
                        if (
                            response.get("ok")
                            and message.get("command") == "arm"
                        ):
                            gate.cancel()
                            session.event(
                                "arm_reply_failed",
                                state=session.status(),
                            )

            session.event(
                "session_ending",
                state=session.status(),
            )

        finally:
            gate.cancel()
            listener.close()

            if proxy is not None:
                if thread is not None and thread.is_alive():
                    proxy.shutdown()
                    thread.join(3)

                proxy.server_close()

            if owned_inode is not None and socket_path.is_socket():
                if socket_path.lstat().st_ino == owned_inode:
                    socket_path.unlink()

            session.event(
                "controller_stopped",
                state=session.status(),
            )


def request(socket_path, payload):
    with socket.socket(
        socket.AF_UNIX, socket.SOCK_STREAM
    ) as client:
        client.settimeout(2)
        client.connect(str(private_path(socket_path)))

        frame(client, payload)

        return receive(client)


def main():
    parser = argparse.ArgumentParser(description=__doc__)

    parser.add_argument("--socket", type=Path, required=True)
    parser.add_argument("--run-id", required=True)

    commands = parser.add_subparsers(
        dest="command", required=True
    )

    start = commands.add_parser("start")
    start.add_argument("--journal", type=Path, required=True)
    start.add_argument(
        "--session-s", type=int, default=MAX_SESSION_S
    )

    arm = commands.add_parser("arm")
    arm.add_argument("--delay-ms", type=int, required=True)
    arm.add_argument("--duration-s", type=int, required=True)

    for command in ("status", "cancel", "stop"):
        commands.add_parser(command)

    args = parser.parse_args()

    try:
        validate_uuid(args.run_id)

        if args.command == "start":
            interrupted = [False]

            def stop_signal(*_):
                interrupted[0] = True

            signal.signal(signal.SIGTERM, stop_signal)
            signal.signal(signal.SIGINT, stop_signal)

            serve(
                args.run_id,
                args.socket,
                args.journal,
                args.session_s,
                should_stop=lambda: interrupted[0],
            )

            return 0

        payload = {
            "run_id": args.run_id,
            "command": args.command,
        }

        if args.command == "arm":
            payload.update(
                delay_ms=args.delay_ms,
                duration_s=args.duration_s,
            )

        result = request(args.socket, payload)

        print(json.dumps(result))

        return 0 if result["ok"] else 1

    except (ValueError, RuntimeError, OSError) as exc:
        print(json.dumps({
            "ok": False,
            "error": str(exc),
        }))

        return 1


if __name__ == "__main__":
    raise SystemExit(main())
