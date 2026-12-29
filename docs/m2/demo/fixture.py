"""Deterministic Prometheus HTTP fixture and ETL rehearsal on a local socket."""

from collections import Counter
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
from threading import Thread
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import psycopg

from data.datasets.run_importer import ExperimentRun
from data.datasets.run_repository import RunRepository
from data.etl.catalog import load_catalog
from data.etl.extraction import extract_feature_batch
from data.etl.pipeline import run_once
from data.etl.prometheus_client import PrometheusClient
from data.etl.repository import FeatureRepository

FIXTURE_START = datetime(2000, 1, 2, tzinfo=timezone.utc)
BASE_TIMESTAMP = int(FIXTURE_START.timestamp())
TARGET = "s3.lab-api"
SOURCE = "m2-demo-prometheus"


def minute(offset):
    return FIXTURE_START + timedelta(minutes=offset)


def prometheus_fixture(catalog):
    targets = [target.target_id for target in catalog.targets.values()]
    metric_names = {spec.prometheus_name: name for name, spec in catalog.metrics.items()}
    requests = Counter()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlsplit(self.path)
            arguments = parse_qs(url.query)
            assert url.path == "/api/v1/query"
            name, raw_duration = arguments["query"][0].split("[")
            end = int(arguments["time"][0])
            start = end - int(raw_duration.removesuffix("s]"))
            metric = metric_names[name]
            requests[metric] += 1
            results = []
            for target in targets:
                if metric not in catalog.required_metrics_for(target):
                    continue
                values = []
                for timestamp in range(start + 15, end + 1, 15):
                    offset = timestamp - BASE_TIMESTAMP
                    if target == TARGET and 240 < offset <= 300:
                        continue
                    value = "1"
                    if target == TARGET and metric == "cpu_pct":
                        value = "38.5"
                        if 180 < offset <= 240 and offset % 60 in (0, 45):
                            value = "NaN"
                    values.append([timestamp, value])
                results.append({"metric": {"target_id": target}, "values": values})
            body = json.dumps({
                "status": "success",
                "data": {"resultType": "matrix", "result": results},
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            return

    return ThreadingHTTPServer(("127.0.0.1", 0), Handler), requests


def add_synthetic_runs(connection, approval_path):
    specs = [
        ("healthy_variable", 0, 9, None),
        ("cpu_pressure", 22, 34, (26, 30)),
        ("ram_pressure", 48, 60, (52, 56)),
    ]
    runs = []
    records = []
    for index, (scenario, start, end, transitions) in enumerate(specs, 1):
        run_id = str(UUID(int=index))
        config_hash = sha256(f"synthetic:m2-demo:{scenario}".encode()).hexdigest()
        runs.append(ExperimentRun(run_id, TARGET, scenario, minute(start), minute(end), [], "done", config_hash))
        record = {
            "run_id": run_id,
            "config_hash": config_hash,
            "config_hash_verified": True,
            "evidence_ref": f"synthetic:m2-demo:{scenario}",
        }
        if transitions is None:
            record["label"] = "normal"
        else:
            fault_start, recovery_start = transitions
            record["phases"] = [
                {"phase": name, "start_utc": minute(a).isoformat(), "end_utc": minute(b).isoformat()}
                for name, a, b in (
                    ("baseline", start, fault_start), ("fault", fault_start, recovery_start),
                    ("recovery", recovery_start, end),
                )
            ]
        records.append(record)
    assert RunRepository(connection).upsert_many(runs).inserted == 3
    approval_path.write_text(json.dumps({"version": 2, "runs": records}, indent=2) + "\n")


def run(approval_path):
    socket = Path(os.environ["PGHOST"])
    assert socket.is_absolute() and socket.parent.name.startswith("aiops-m2-demo-")
    assert socket.name == "source" and os.environ["PGDATABASE"] == "aiops"
    catalog = load_catalog()
    server, requests = prometheus_fixture(catalog)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    client = PrometheusClient(f"http://127.0.0.1:{server.server_port}")
    try:
        with psycopg.connect("", autocommit=True, options="-c timezone=UTC") as connection:
            assert connection.execute("SELECT current_user").fetchone() == ("aiops_ingest_svc",)
            repository = FeatureRepository(connection)
            now = minute(60) + timedelta(seconds=30)
            batch = run_once(client, catalog, repository, source=SOURCE, bootstrap_windows=60, now=now)
            assert batch.inserted_rows == 240 and batch.affected_rows == 240
            assert batch.quality_counts == {"valid": 238, "partial": 1, "missing": 1}
            checkpoint = int(minute(60).timestamp())
            assert batch.checkpoint_after == repository.get_checkpoint(SOURCE) == checkpoint
            query = "SELECT count(*), count(DISTINCT (target_id,window_end)) FROM features"
            assert connection.execute(query).fetchone() == (240, 240)
            before_idle = sum(requests.values())
            idle = run_once(client, catalog, repository, source=SOURCE, now=now)
            assert idle.affected_rows == 0 and sum(requests.values()) == before_idle
            raw_replay = extract_feature_batch(client, catalog, batch.start, batch.end)
            forced_replay = repository.upsert_features(raw_replay)
            assert forced_replay == 0 and connection.execute(query).fetchone() == (240, 240)
            assert repository.get_checkpoint(SOURCE) == checkpoint
            qualities = connection.execute(
                "SELECT quality, cpu_pct, counts->>'cpu_pct' FROM features "
                "WHERE target_id=%s AND window_end IN (%s,%s,%s) ORDER BY window_end",
                (TARGET, minute(3), minute(4), minute(5)),
            ).fetchall()
            assert qualities == [("valid", 38.5, "4"), ("partial", 38.5, "2"), ("missing", None, "0")]
            add_synthetic_runs(connection, approval_path)
        print(json.dumps({
            "synthetic": True, "http_requests": sum(requests.values()),
            "feature_rows": batch.inserted_rows, "distinct_feature_keys": 240,
            "quality": batch.quality_counts, "checkpoint_utc": minute(60).isoformat(),
            "idle_affected_rows": idle.affected_rows, "forced_replay_affected_rows": forced_replay,
            "fixture_cpu_pct_and_counts": qualities,
        }, indent=2))
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


if __name__ == "__main__":
    run(Path(sys.argv[1]))
