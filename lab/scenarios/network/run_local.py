"""Local-only rehearsal of the network experiment lifecycle."""

import argparse
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import math
from pathlib import Path
from statistics import median
from threading import Thread
import time
from urllib.request import urlopen
from uuid import uuid4

from lab.scenarios.network.proxy import FaultGate, LabProxy


def utc():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_record(path, record):
    if path.exists():
        raise FileExistsError(path)

    temporary = path.with_suffix(".partial")

    with temporary.open("x") as stream:
        stream.write(json.dumps(record, sort_keys=True) + "\n")
        stream.flush()

    temporary.rename(path)


def append_event(path, record):
    with path.open("a") as stream:
        stream.write(json.dumps(record, sort_keys=True) + "\n")


class LocalFixture(BaseHTTPRequestHandler):
    def do_GET(self):
        payload = b"healthy"

        self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_args):
        pass


def measure(url):
    started = time.monotonic()

    with urlopen(url, timeout=3) as response:
        if response.status != 200:
            raise RuntimeError("Unexpected response status")

        response.read()

    return (time.monotonic() - started) * 1000


def observe_phase(run, name, gate, url, deadline):
    measurements = []
    first = None
    last = None

    while time.monotonic() < deadline:
        before, delay = gate.snapshot()

        if before != name:
            if name == "fault" and before == "recovery":
                break

            raise RuntimeError("Unexpected proxy phase")

        started = utc()
        latency_ms = measure(url)
        finished = utc()

        after, _ = gate.snapshot()

        observed_phase = (
            name if before == after else "transition"
        )

        append_event(run / "timeline.ndjson", {
            "event": "observation",
            "phase": observed_phase,
            "start_utc": started,
            "end_utc": finished,
            "injected_delay_ms": delay,
            "latency_ms": latency_ms,
        })

        if observed_phase == name:
            measurements.append(latency_ms)

            if first is None:
                first = started

            last = finished

        remaining = deadline - time.monotonic()

        if remaining > 0:
            time.sleep(min(0.2, remaining))

    if not measurements:
        raise RuntimeError(f"No usable observations: {name}")

    append_event(run / "timeline.ndjson", {
        "event": "phase_observed",
        "phase": name,
        "start_utc": first,
        "end_utc": last,
        "observations": len(measurements),
        "median_latency_ms": median(measurements),
        "local_only": True,
    })

    return measurements


def stop_server(server, thread):
    server.shutdown()
    server.server_close()
    thread.join(timeout=3)

    if thread.is_alive():
        raise RuntimeError("Server cleanup not confirmed")


def run_local_experiment(
    root,
    *,
    baseline_s=2,
    fault_s=3,
    recovery_s=2,
    delay_ms=250,
):
    for duration in (baseline_s, fault_s, recovery_s):
        if type(duration) is not int or not 1 <= duration <= 10:
            raise ValueError("Local rehearsal duration must be 1..10s")

    if type(delay_ms) is not int or not 1 <= delay_ms <= 500:
        raise ValueError("Invalid latency")

    root = Path(root).resolve(strict=True)

    if (
        not root.is_relative_to(Path("/tmp").resolve())
        or root == Path("/tmp")
        or root.stat().st_mode & 0o077
    ):
        raise ValueError("Private /tmp rehearsal directory required")

    run_id = str(uuid4())
    run = root / run_id
    run.mkdir(mode=0o700)

    gate = FaultGate()

    upstream = HTTPServer(("127.0.0.1", 0), LocalFixture)
    upstream_thread = Thread(
        target=upstream.serve_forever,
        daemon=True,
    )
    upstream_thread.start()

    proxy = None
    proxy_thread = None

    try:
        proxy = LabProxy(
            ("127.0.0.1", 0),
            upstream_host="127.0.0.1",
            upstream_port=upstream.server_port,
            gate=gate,
        )

        proxy_thread = Thread(
            target=proxy.serve_forever,
            daemon=True,
        )
        proxy_thread.start()

        url = f"http://127.0.0.1:{proxy.server_port}/health"

        config = {
            "run_id": run_id,
            "target_id": "local.proxy",
            "scenario": "network_degradation_local",
            "local_only": True,
            "baseline_s": baseline_s,
            "fault_s": fault_s,
            "recovery_s": recovery_s,
            "delay_ms": delay_ms,
            "proxy_sha256": digest(
                Path(__file__).with_name("proxy.py")
            ),
            "runner_sha256": digest(Path(__file__)),
        }

        write_record(run / "config.json", config)

        config_hash = digest(run / "config.json")
        start = utc()

        write_record(run / "run.started.ndjson", {
            "run_id": run_id,
            "target_id": "local.proxy",
            "scenario": "network_degradation_local",
            "start_utc": start,
            "status": "running",
            "config_hash": config_hash,
            "expected_symptoms": ["proxy_latency_increase"],
            "local_only": True,
        })

        started = time.monotonic()
        code = 1

        try:
            baseline = observe_phase(
                run, "baseline", gate, url,
                time.monotonic() + baseline_s,
            )

            gate.arm(delay_ms, fault_s)

            append_event(run / "timeline.ndjson", {
                "event": "fault_armed",
                "timestamp_utc": utc(),
            })

            fault = observe_phase(
                run, "fault", gate, url, gate.deadline,
            )

            if gate.snapshot() != ("recovery", 0):
                raise RuntimeError("Fault did not expire")

            recovery = observe_phase(
                run, "recovery", gate, url,
                time.monotonic() + recovery_s,
            )

            summary = {
                "baseline_median_ms": median(baseline),
                "fault_median_ms": median(fault),
                "recovery_median_ms": median(recovery),
            }

            write_record(run / "summary.json", summary)

            if (
                summary["fault_median_ms"]
                - summary["baseline_median_ms"]
                < delay_ms * 0.75
            ):
                raise RuntimeError("Latency increase not demonstrated")

            code = 0

        except KeyboardInterrupt:
            code = 130

        except Exception as exc:
            append_event(run / "timeline.ndjson", {
                "event": "failure",
                "timestamp_utc": utc(),
                "error": type(exc).__name__,
            })

        finally:
            gate.cancel()

    finally:
        try:
            if proxy is not None and proxy_thread is not None:
                stop_server(proxy, proxy_thread)
            elif proxy is not None:
                proxy.server_close()
        finally:
            stop_server(upstream, upstream_thread)

    append_event(run / "timeline.ndjson", {
        "event": "cleanup_verified",
        "timestamp_utc": utc(),
    })

    write_record(run / "run.finished.ndjson", {
        "run_id": run_id,
        "end_utc": utc(),
        "duration_s": max(1, math.ceil(time.monotonic() - started)),
        "status": (
            "completed" if code == 0 else "failed_or_interrupted"
        ),
        "exit_code": code,
        "config_hash": config_hash,
        "local_only": True,
    })

    return run, code


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--baseline-s", type=int, default=2)
    parser.add_argument("--fault-s", type=int, default=3)
    parser.add_argument("--recovery-s", type=int, default=2)
    parser.add_argument("--delay-ms", type=int, default=250)

    args = parser.parse_args()

    run, code = run_local_experiment(
        args.output_root,
        baseline_s=args.baseline_s,
        fault_s=args.fault_s,
        recovery_s=args.recovery_s,
        delay_ms=args.delay_ms,
    )

    print("Local evidence:", run)

    if (run / "summary.json").exists():
        print((run / "summary.json").read_text())

    return code


if __name__ == "__main__":
    raise SystemExit(main())
