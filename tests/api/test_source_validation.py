"""Sources invalides : toujours 503, jamais 500 ni fausse liste vide (relecture M1, PR #35)."""

import json

import pytest
from fastapi.testclient import TestClient

from aiops_api.deps import DEFAULT_FIXTURES_DIR
from aiops_api.main import app

client = TestClient(app, headers={"Authorization": "Bearer " + "r" * 32})  # jeton "read" (conftest)
VALID_RESULTS = (DEFAULT_FIXTURES_DIR / "results.json").read_text(encoding="utf-8")
VALID_INCIDENTS = (DEFAULT_FIXTURES_DIR / "incidents.json").read_text(encoding="utf-8")


def make_source(tmp_path, monkeypatch, results=VALID_RESULTS, incidents=VALID_INCIDENTS):
    (tmp_path / "results.json").write_text(results, encoding="utf-8")
    (tmp_path / "incidents.json").write_text(incidents, encoding="utf-8")
    monkeypatch.setenv("AIOPS_FIXTURES_DIR", str(tmp_path))


BAD_CONTENTS = {
    "malformed_json": "{ not json",
    "missing_items": json.dumps({"synthetic": True}),
    "items_not_a_list": json.dumps({"items": {"a": 1}}),
    "top_level_list": json.dumps([{"a": 1}]),
    "invalid_item": json.dumps({"items": [{"incident_id": "x"}]}),
}


@pytest.mark.parametrize("case", sorted(BAD_CONTENTS))
def test_invalid_incidents_source_returns_503_everywhere(case, tmp_path, monkeypatch):
    make_source(tmp_path, monkeypatch, incidents=BAD_CONTENTS[case])
    assert client.get("/ready").status_code == 503
    response = client.get("/api/v1/incidents")
    assert response.status_code == 503
    assert response.json() == {"detail": "source unavailable"}


@pytest.mark.parametrize("case", sorted(BAD_CONTENTS))
def test_invalid_results_source_returns_503_everywhere(case, tmp_path, monkeypatch):
    make_source(tmp_path, monkeypatch, results=BAD_CONTENTS[case])
    assert client.get("/ready").status_code == 503
    assert client.get("/api/v1/results").status_code == 503


def test_valid_but_empty_source_is_ready_and_returns_empty_list(tmp_path, monkeypatch):
    empty = json.dumps({"synthetic": True, "items": []})
    make_source(tmp_path, monkeypatch, results=empty, incidents=empty)
    assert client.get("/ready").status_code == 200
    response = client.get("/api/v1/incidents")
    assert response.status_code == 200
    assert response.json()["items"] == []


def test_openapi_documents_503():
    paths = app.openapi()["paths"]
    for path in ("/ready", "/api/v1/results", "/api/v1/incidents"):
        assert "503" in paths[path]["get"]["responses"], path
