"""Sonde Blackbox reelle (Prometheus) pour la resolution des incidents d'application."""

import json
import os
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from aiops_api.models.result import AnalysisResult
from aiops_api.repositories.incident_store import InMemoryIncidentStore
from aiops_api.services.blackbox_probe import PrometheusProbe
from aiops_api.worker.incident_worker import IncidentWorker

W = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)


def body(*values: str) -> dict:
    return {"status": "success", "data": {"resultType": "vector", "result": [
        {"metric": {"target_id": "s3.lab-api"}, "value": [W.timestamp(), v]} for v in values]}}


def probe_with(response=None, error: Exception | None = None):
    calls = []

    def fetch(url, params, timeout):
        calls.append((url, params, timeout))
        if error is not None:
            raise error
        return response

    return PrometheusProbe("http://prom:9090/", fetch=fetch), calls


# --- logique pure -------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [("1", "ok"), ("0", "failed"), ("0.5", "unknown"), ("NaN", "unknown")])
def test_min_probe_success_over_the_window(value, expected):
    probe, _ = probe_with(body(value))
    assert probe("s3.lab-api", W) == expected


def test_query_targets_the_window_itself_not_now():
    probe, calls = probe_with(body("1"))
    probe("s3.lab-api", W)
    ((url, params, timeout),) = calls
    assert url == "http://prom:9090/api/v1/query"
    s = 'probe_success{job="blackbox", target_id="s3.lab-api"}'
    assert params["query"] == f"min_over_time({s}[1m]) and count_over_time({s}[1m]) >= 3"
    assert params["time"] == f"{W.timestamp():.3f}"
    assert timeout == 3.0


def test_host_targets_never_query_prometheus():
    probe, calls = probe_with(body("0"))
    assert probe("s1.host", W) == "not_applicable"
    assert calls == []


@pytest.mark.parametrize("response", [
    {"status": "success", "data": {"result": []}},          # aucune serie (Blackbox absent)
    body("1", "1"),                                          # plusieurs series : ambigu
    {"status": "error", "error": "bad query"},
    {"status": "success", "data": {"result": [{"metric": {}}]}},
    "not a dict",
])
def test_no_evidence_is_unknown_never_ok(response):
    probe, _ = probe_with(response)
    assert probe("s3.lab-api", W) == "unknown"


@pytest.mark.parametrize("error", [OSError("refused"), TimeoutError("slow"), ValueError("bad json")])
def test_prometheus_errors_are_unknown(error):
    probe, _ = probe_with(error=error)
    assert probe("s3.lab-api", W) == "unknown"


def test_suspicious_target_id_is_not_injected_in_promql():
    probe, calls = probe_with(body("1"))
    assert probe('x"} or vector(1) #', W) == "unknown"
    assert calls == []


def test_missing_window_is_unknown():
    probe, calls = probe_with(body("1"))
    assert probe("s3.lab-api") == "unknown"
    assert calls == []


# --- couverture des echantillons (review M1 sur #53) ---------------------------------

def test_insufficient_probe_samples_is_unknown():
    """Trop peu de sondes dans la minute : Prometheus ne renvoie aucune serie -> unknown."""
    probe, calls = probe_with({"status": "success", "data": {"resultType": "vector", "result": []}})
    assert probe("s3.lab-api", W) == "unknown"
    assert "count_over_time(" in calls[0][1]["query"] and ">= 3" in calls[0][1]["query"]


def test_min_samples_is_configurable_and_validated():
    probe, calls = probe_with(body("1"))
    PrometheusProbe("http://prom", fetch=probe.fetch, min_samples=4)("s3.lab-api", W)
    assert calls[-1][1]["query"].endswith(">= 4")
    with pytest.raises(ValueError):
        PrometheusProbe("http://prom", min_samples=0)


# --- vrai HTTP : faux Prometheus local ------------------------------------------

class FakePrometheus(BaseHTTPRequestHandler):
    reply: dict = body("1")
    delay: float = 0.0
    queries: list = []

    def do_GET(self):  # noqa: N802
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        FakePrometheus.queries.append(qs)
        time.sleep(FakePrometheus.delay)
        data = json.dumps(FakePrometheus.reply).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture
def fake_prometheus():
    FakePrometheus.reply, FakePrometheus.delay, FakePrometheus.queries = body("1"), 0.0, []
    server = HTTPServer(("127.0.0.1", 0), FakePrometheus)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_real_http_query(fake_prometheus):
    assert PrometheusProbe(fake_prometheus)("s3.lab-api", W) == "ok"
    (qs,) = FakePrometheus.queries
    assert qs["time"] == [f"{W.timestamp():.3f}"]


def test_slow_prometheus_times_out_to_unknown(fake_prometheus):
    FakePrometheus.delay = 1.0
    assert PrometheusProbe(fake_prometheus, timeout=0.2)("s3.lab-api", W) == "unknown"


def test_system_proxy_is_ignored(fake_prometheus, monkeypatch):
    """Un proxy systeme (HTTP_PROXY) ne doit pas detourner la requete vers Prometheus."""
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    assert PrometheusProbe(fake_prometheus)("s3.lab-api", W) == "ok"


def test_unreachable_prometheus_is_unknown():
    assert PrometheusProbe("http://127.0.0.1:1", timeout=0.5)("s3.lab-api", W) == "unknown"


# --- worker + vraie sonde : un incident d'application peut enfin se fermer ------

def app_result(m: int, flag: bool) -> AnalysisResult:
    w = (W + timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return AnalysisResult.model_validate({
        "result_id": f"00000000-0000-4000-8000-{m:012d}", "target_id": "s3.lab-api",
        "window_end": w, "future_ts": w, "kind": "anomaly", "metric": "cpu_pct",
        "method": "static", "score": 5.0 if flag else -50.0, "threshold": 0.0, "value": None,
        "unit": "pct", "horizon_s": 0, "eta_s": None, "model_version": "baseline-dev-v1",
        "quality": "valid", "is_anomaly": flag, "breach_predicted": None})


def run_app_incident(fake_url: str, probe_value: str) -> list:
    results = [app_result(0, True)] + [app_result(m, False) for m in (1, 2, 3)]
    store = InMemoryIncidentStore()
    worker = IncidentWorker(lambda w: [r for r in results if r.window_end == w], store,
                            probe=PrometheusProbe(fake_url))
    FakePrometheus.reply = body(probe_value)
    for m in range(4):
        worker.run_once(W + timedelta(minutes=m, seconds=65))
    return store.list_incidents()


def test_app_incident_resolves_when_blackbox_says_ok(fake_prometheus):
    (incident,) = run_app_incident(fake_prometheus, "1")
    assert incident.status == "resolved"


def test_app_incident_stays_open_when_blackbox_fails(fake_prometheus):
    incidents = {i.type: i for i in run_app_incident(fake_prometheus, "0")}
    assert incidents["anomaly:cpu_pct"].status == "open"
    # sonde en echec 4 minutes de suite (>= 3) : incident de disponibilite ouvert en plus
    assert incidents["availability"].status == "open"


# --- verification en direct (tunnel SSH vers le vrai Prometheus) ----------------

LIVE = os.environ.get("AIOPS_TEST_PROMETHEUS_URL")


@pytest.mark.skipif(not LIVE, reason="AIOPS_TEST_PROMETHEUS_URL not set")
def test_live_prometheus_answers_for_lab_api():
    window = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=1)
    assert PrometheusProbe(LIVE)("s3.lab-api", window) in ("ok", "failed")


@pytest.mark.skipif(not LIVE, reason="AIOPS_TEST_PROMETHEUS_URL not set")
def test_live_coverage_guard_really_filters_in_promql():
    """Vrai Prometheus : exiger plus de sondes qu'il n'en existe (> 4/min) donne unknown."""
    window = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=1)
    assert PrometheusProbe(LIVE, min_samples=3)("s3.lab-api", window) in ("ok", "failed")
    assert PrometheusProbe(LIVE, min_samples=50)("s3.lab-api", window) == "unknown"


# --- review M1 sur #64 : cibles Blackbox d'apres la configuration de Prometheus -----------------

def test_configured_targets_come_from_prometheus_blackbox_job():
    calls = []
    body = {"status": "success", "data": {"activeTargets": [
        {"labels": {"job": "blackbox", "target_id": "s3.lab-api"}},
        {"labels": {"job": "blackbox", "target_id": "s1.host"}},           # hote : pas de sonde HTTP
        {"labels": {"job": "node", "target_id": "s2.lab-x"}},              # autre job
        {"labels": {"job": "blackbox", "target_id": 'x"} or vector(1) #'}},  # id suspect
        {"labels": {"job": "blackbox"}},                                    # sans target_id
        "garbage",
    ]}}

    def fetch(url, params, timeout):
        calls.append((url, params))
        return body
    probe = PrometheusProbe("http://prom:9090/", fetch=fetch)
    assert probe.configured_targets() == {"s3.lab-api"}
    assert calls == [("http://prom:9090/api/v1/targets", {"state": "active"})]


@pytest.mark.parametrize("answer", [{"status": "error"}, [], None])
def test_configured_targets_refuse_a_bad_answer(answer):
    probe = PrometheusProbe("http://prom:9090", fetch=lambda *a: answer)
    with pytest.raises(ValueError):
        probe.configured_targets()
