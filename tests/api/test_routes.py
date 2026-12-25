"""Tests des routes /ready, /api/v1/results et /api/v1/incidents."""

import pytest
from fastapi.testclient import TestClient

from aiops_api.deps import DEFAULT_FIXTURES_DIR
from aiops_api.main import app

client = TestClient(app, headers={"Authorization": "Bearer " + "r" * 32})  # jeton "read" (conftest)


@pytest.fixture(autouse=True)
def use_repo_fixtures(monkeypatch):
    """Chaque test utilise les fixtures du depot, sauf s'il change la variable."""
    monkeypatch.setenv("AIOPS_FIXTURES_DIR", str(DEFAULT_FIXTURES_DIR))


def test_ready_when_fixtures_exist():
    response = client.get("/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_ready_returns_503_when_source_missing(monkeypatch, tmp_path):
    monkeypatch.setenv("AIOPS_FIXTURES_DIR", str(tmp_path / "absent"))
    response = client.get("/ready")
    assert response.status_code == 503


def test_results_envelope_and_order():
    response = client.get("/api/v1/results")
    assert response.status_code == 200
    body = response.json()
    assert body["schema_version"] == 1
    assert body["next_cursor"] is None
    window_ends = [r["window_end"] for r in body["items"]]
    assert window_ends == sorted(window_ends, reverse=True)


def test_results_filter_by_target_and_kind():
    response = client.get("/api/v1/results", params={"target_id": "s3.lab-disk", "kind": "forecast"})
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["breach_predicted"] is True


def test_results_limit_out_of_range_returns_422():
    assert client.get("/api/v1/results", params={"limit": 0}).status_code == 422
    assert client.get("/api/v1/results", params={"limit": 501}).status_code == 422


def test_results_unknown_kind_returns_422():
    assert client.get("/api/v1/results", params={"kind": "other"}).status_code == 422


def test_results_unknown_target_returns_empty_list():
    response = client.get("/api/v1/results", params={"target_id": "nope"})
    assert response.status_code == 200
    assert response.json()["items"] == []


def test_incidents_filter_by_status():
    response = client.get("/api/v1/incidents", params={"status": "open"})
    items = response.json()["items"]
    assert response.status_code == 200
    assert [i["status"] for i in items] == ["open"]


def test_source_unavailable_returns_503(monkeypatch, tmp_path):
    monkeypatch.setenv("AIOPS_FIXTURES_DIR", str(tmp_path / "absent"))
    response = client.get("/api/v1/incidents")
    assert response.status_code == 503
    assert response.json() == {"detail": "source unavailable"}
