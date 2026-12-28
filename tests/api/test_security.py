"""Securite de l'API (issue #28) : auth privee par roles, refus 401/403, validation des entrees."""

import pytest
from fastapi.testclient import TestClient

from aiops_api.deps import DEFAULT_FIXTURES_DIR
from aiops_api.main import MAX_BODY_BYTES, app

READ = "r" * 32            # configure par conftest.py
WEBHOOK = "w" * 32
client = TestClient(app)


def bearer(token: str) -> dict:
    return {"Authorization": "Bearer " + token}


def am_message() -> dict:
    return {"version": "4", "groupKey": "g", "status": "firing", "receiver": "aiops-api",
            "alerts": [{"status": "firing", "labels": {"alertname": "AIOpsApiDown"},
                        "startsAt": "2026-12-25T10:00:00Z", "fingerprint": "fp"}]}


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("AIOPS_FIXTURES_DIR", str(DEFAULT_FIXTURES_DIR))
    monkeypatch.delenv("AIOPS_DATABASE_URL", raising=False)
    monkeypatch.delenv("AIOPS_WEBHOOK_TOKEN_FILE", raising=False)
    monkeypatch.setenv("AIOPS_WEBHOOK_TOKEN", WEBHOOK)


# --- 401 / 403 / 200 ---------------------------------------------------------------------

@pytest.mark.parametrize("path", ["/api/v1/results", "/api/v1/incidents"])
@pytest.mark.parametrize("headers, code", [
    ({}, 401),                                         # jeton absent
    ({"Authorization": "Basic " + READ}, 401),         # mauvais schema
    ({"Authorization": "Bearer"}, 401),                # jeton vide
    (bearer("x" * 32), 401),                           # jeton inconnu
    (bearer(READ[:-1]), 401),                          # jeton presque juste
    (bearer(WEBHOOK), 403),                            # jeton valide d'un autre role
    (bearer(READ), 200),
])
def test_read_routes_require_the_read_role(path, headers, code):
    r = client.get(path, headers=headers)
    assert r.status_code == code, r.text
    if code == 401:
        assert r.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.parametrize("headers, code", [
    ({}, 401), (bearer("x" * 32), 401), (bearer(READ), 403), (bearer(WEBHOOK), 200),
])
def test_webhook_requires_the_webhook_role(headers, code):
    r = client.post("/internal/v1/notifications", json=am_message(), headers=headers)
    assert r.status_code == code, r.text


@pytest.mark.parametrize("path", ["/health", "/ready", "/metrics"])
def test_probes_and_metrics_stay_open(path):
    assert client.get(path).status_code == 200


# --- jamais ouvert par defaut (503) -------------------------------------------------------

def test_read_token_not_configured_refuses_everyone(monkeypatch):
    monkeypatch.delenv("AIOPS_READ_TOKEN")
    assert client.get("/api/v1/results", headers=bearer(READ)).status_code == 503
    assert client.get("/api/v1/results").status_code == 503


def test_short_read_token_is_treated_as_not_configured(monkeypatch):
    monkeypatch.setenv("AIOPS_READ_TOKEN", "short-15-chars!")
    assert client.get("/api/v1/results", headers=bearer("short-15-chars!")).status_code == 503


def test_same_token_for_both_roles_is_refused(monkeypatch):
    monkeypatch.setenv("AIOPS_WEBHOOK_TOKEN", READ)       # roles indistinguables
    assert client.get("/api/v1/results", headers=bearer(READ)).status_code == 503
    assert client.post("/internal/v1/notifications", json=am_message(),
                       headers=bearer(READ)).status_code == 503


def test_read_token_from_file(monkeypatch, tmp_path):
    f = tmp_path / "read_token"
    f.write_text("f" * 40 + "\n")
    monkeypatch.setenv("AIOPS_READ_TOKEN_FILE", str(f))
    assert client.get("/api/v1/results", headers=bearer("f" * 40)).status_code == 200
    monkeypatch.setenv("AIOPS_READ_TOKEN_FILE", str(tmp_path / "absent"))
    assert client.get("/api/v1/results", headers=bearer("f" * 40)).status_code == 503


# --- validation des entrees (422 / 413) ---------------------------------------------------

@pytest.mark.parametrize("target", ["s1;drop table incidents", "../etc/passwd", "s1 host",
                                    "-s1", "a" * 65, "s1.host'--", ""])
def test_invalid_target_id_is_rejected(target):
    r = client.get("/api/v1/results", params={"target_id": target}, headers=bearer(READ))
    assert r.status_code == 422, target


@pytest.mark.parametrize("target", ["s1.host", "s3.lab-api", "s3.lab-disk", "a" * 64])
def test_valid_target_ids_are_accepted(target):
    assert client.get("/api/v1/results", params={"target_id": target},
                      headers=bearer(READ)).status_code == 200


def test_too_large_body_is_rejected_with_content_length():
    big = b"x" * (MAX_BODY_BYTES + 1)
    r = client.post("/internal/v1/notifications", content=big,
                    headers={**bearer(WEBHOOK), "Content-Type": "application/json"})
    assert r.status_code == 413


def test_too_large_body_is_rejected_without_content_length():
    def chunks():                                   # envoi par morceaux, sans Content-Length
        for _ in range(MAX_BODY_BYTES // 65536 + 2):
            yield b"x" * 65536
    r = client.post("/internal/v1/notifications", content=chunks(),
                    headers={**bearer(WEBHOOK), "Content-Type": "application/json"})
    assert r.status_code == 413


def test_normal_body_is_accepted():
    body = am_message()
    body["alerts"][0]["fingerprint"] = "fp-unique-body-size"     # pas un doublon d'un autre test
    r = client.post("/internal/v1/notifications", json=body, headers=bearer(WEBHOOK))
    assert r.status_code == 200 and r.json() == {"received": 1, "duplicates": 0}
