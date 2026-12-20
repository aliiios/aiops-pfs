"""Tests de GET /metrics (contrat M4 -> M1 -> Alertmanager)."""

import json

import pytest
from fastapi.testclient import TestClient

from aiops_api.deps import DEFAULT_FIXTURES_DIR
from aiops_api.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def use_repo_fixtures(monkeypatch):
    monkeypatch.setenv("AIOPS_FIXTURES_DIR", str(DEFAULT_FIXTURES_DIR))


def test_metrics_is_prometheus_text():
    response = client.get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")


def test_source_up_is_published():
    assert "aiops_source_up 1.0" in client.get("/metrics").text


def test_only_active_incidents_are_published():
    body = client.get("/metrics").text
    active = [line for line in body.splitlines() if line.startswith("aiops_incident_active{")]
    assert active == [
        'aiops_incident_active{severity="warning",target_id="s3.lab-api",type="cpu_anomaly"} 1.0'
    ]  # l'incident "resolved" des fixtures n'apparait pas


def test_status_is_not_a_label():
    body = client.get("/metrics").text
    assert "status=" not in body


def test_unknown_incident_stays_active(tmp_path, monkeypatch):
    data = json.loads((DEFAULT_FIXTURES_DIR / "incidents.json").read_text(encoding="utf-8"))
    data["items"][0]["status"] = "unknown"
    (tmp_path / "incidents.json").write_text(json.dumps(data), encoding="utf-8")
    (tmp_path / "results.json").write_text(
        (DEFAULT_FIXTURES_DIR / "results.json").read_text(encoding="utf-8"), encoding="utf-8"
    )
    monkeypatch.setenv("AIOPS_FIXTURES_DIR", str(tmp_path))
    assert 'target_id="s3.lab-api",type="cpu_anomaly"} 1.0' in client.get("/metrics").text


def test_broken_source_reports_source_down_without_incident_series(tmp_path, monkeypatch):
    monkeypatch.setenv("AIOPS_FIXTURES_DIR", str(tmp_path / "absent"))
    response = client.get("/metrics")
    assert response.status_code == 200
    assert "aiops_source_up 0.0" in response.text
    assert "aiops_incident_active{" not in response.text
