"""Webhook Alertmanager -> API (issue #26) : firing, resolved, retry, securite.

Stockage en memoire ici ; les memes cas contre PostgreSQL sont dans test_postgres.py.
"""

import copy
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from aiops_api.main import app
from aiops_api.repositories.notification_store import InMemoryNotificationStore
from aiops_api.routes.notifications import get_notification_store

URL = "/internal/v1/notifications"
TOKEN = "test-token-1234567890"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
REPO = Path(__file__).resolve().parents[2]


def alert(status: str = "firing", fingerprint: str = "a1b2c3", starts: str = "2026-12-20T10:00:00Z") -> dict:
    return {
        "status": status,
        "labels": {"alertname": "AIOpsIncidentActive", "target_id": "s1.host",
                   "type": "anomaly:cpu_pct", "severity": "warning"},
        "annotations": {"summary": "Incident actif"},
        "startsAt": starts,
        "endsAt": "0001-01-01T00:00:00Z" if status == "firing" else "2026-12-20T10:10:00Z",
        "generatorURL": "http://prometheus/graph",
        "fingerprint": fingerprint,
    }


def message(*alerts: dict) -> dict:
    return {
        "version": "4",
        "groupKey": '{}:{alertname="AIOpsIncidentActive"}',
        "truncatedAlerts": 0,
        "status": alerts[0]["status"],
        "receiver": "aiops-api",
        "groupLabels": {"alertname": "AIOpsIncidentActive"},
        "commonLabels": {}, "commonAnnotations": {},
        "externalURL": "http://alertmanager:9093",
        "alerts": list(alerts),
    }


@pytest.fixture
def store(monkeypatch):
    monkeypatch.delenv("AIOPS_DATABASE_URL", raising=False)
    monkeypatch.delenv("AIOPS_WEBHOOK_TOKEN_FILE", raising=False)
    monkeypatch.setenv("AIOPS_WEBHOOK_TOKEN", TOKEN)
    s = InMemoryNotificationStore()
    app.dependency_overrides[get_notification_store] = lambda: s
    yield s
    app.dependency_overrides.clear()


@pytest.fixture
def client(store):
    return TestClient(app)


# --- firing / resolved / retry -------------------------------------------

def test_firing_is_recorded(client, store):
    r = client.post(URL, json=message(alert("firing")), headers=AUTH)
    assert r.status_code == 200
    assert r.json() == {"received": 1, "duplicates": 0}
    (receipt,) = store.receipts.values()
    assert receipt.status == "firing"
    assert receipt.alert_key == "a1b2c3"
    assert (receipt.target_id, receipt.incident_type) == ("s1.host", "anomaly:cpu_pct")
    assert receipt.payload["alert"]["labels"]["alertname"] == "AIOpsIncidentActive"


def test_resolved_is_a_separate_receipt(client, store):
    client.post(URL, json=message(alert("firing")), headers=AUTH)
    r = client.post(URL, json=message(alert("resolved")), headers=AUTH)
    assert r.json() == {"received": 1, "duplicates": 0}
    assert sorted(x.status for x in store.receipts.values()) == ["firing", "resolved"]


def test_retry_of_same_message_is_deduplicated(client, store):
    body = message(alert("firing"))
    first = client.post(URL, json=body, headers=AUTH)
    retry = client.post(URL, json=copy.deepcopy(body), headers=AUTH)
    assert first.json() == {"received": 1, "duplicates": 0}
    assert retry.status_code == 200
    assert retry.json() == {"received": 0, "duplicates": 1}
    assert len(store.receipts) == 1


def test_repeat_notification_is_deduplicated(client, store):
    """repeat_interval : meme alerte, meme etat, meme startsAt -> un seul recu."""
    client.post(URL, json=message(alert("firing")), headers=AUTH)
    again = message(alert("firing"))
    again["groupKey"] = "another-group-key"
    assert client.post(URL, json=again, headers=AUTH).json() == {"received": 0, "duplicates": 1}


def test_same_alert_firing_again_later_is_new(client, store):
    client.post(URL, json=message(alert("firing", starts="2026-12-20T10:00:00Z")), headers=AUTH)
    r = client.post(URL, json=message(alert("firing", starts="2026-12-20T12:00:00Z")), headers=AUTH)
    assert r.json() == {"received": 1, "duplicates": 0}


def test_group_with_several_alerts(client, store):
    body = message(alert("firing", "f1"), alert("firing", "f2"), alert("firing", "f1"))
    assert client.post(URL, json=body, headers=AUTH).json() == {"received": 2, "duplicates": 0}


# --- securite --------------------------------------------------------------

@pytest.mark.parametrize("headers", [
    {},
    {"Authorization": "Bearer wrong"},
    {"Authorization": TOKEN},
    {"Authorization": f"Basic {TOKEN}"},
])
def test_missing_or_wrong_token_is_401_and_nothing_stored(client, store, headers):
    r = client.post(URL, json=message(alert()), headers=headers)
    assert r.status_code == 401
    assert store.receipts == {}


def test_no_token_configured_refuses_everything(client, store, monkeypatch):
    monkeypatch.delenv("AIOPS_WEBHOOK_TOKEN")
    r = client.post(URL, json=message(alert()), headers=AUTH)
    assert r.status_code == 503
    assert store.receipts == {}


def test_token_from_file(client, store, monkeypatch, tmp_path):
    f = tmp_path / "webhook_token"
    f.write_text("from-file-token-0123456789\n", encoding="utf-8")
    monkeypatch.setenv("AIOPS_WEBHOOK_TOKEN_FILE", str(f))
    assert client.post(URL, json=message(alert()), headers=AUTH).status_code == 401
    ok = client.post(URL, json=message(alert()), headers={"Authorization": "Bearer from-file-token-0123456789"})
    assert ok.status_code == 200


def test_unreadable_token_file_refuses_everything(client, store, monkeypatch, tmp_path):
    monkeypatch.setenv("AIOPS_WEBHOOK_TOKEN_FILE", str(tmp_path / "absent"))
    assert client.post(URL, json=message(alert()), headers=AUTH).status_code == 503


# --- erreurs ---------------------------------------------------------------

@pytest.mark.parametrize("mutate", [
    lambda m: m.pop("alerts"),
    lambda m: m.update(alerts=[]),
    lambda m: m["alerts"][0].update(status="pending"),
    lambda m: m["alerts"][0].pop("fingerprint"),
    lambda m: m["alerts"][0].update(startsAt="2026-12-20T10:00:00"),  # sans fuseau
])
def test_malformed_message_is_422(client, store, mutate):
    body = message(alert())
    mutate(body)
    assert client.post(URL, json=body, headers=AUTH).status_code == 422
    assert store.receipts == {}


def test_database_unreachable_is_503_so_alertmanager_retries(store, monkeypatch):
    app.dependency_overrides.clear()
    monkeypatch.setenv("AIOPS_DATABASE_URL", "postgresql://nobody@127.0.0.1:1/aiops")
    r = TestClient(app).post(URL, json=message(alert()), headers=AUTH)
    assert r.status_code == 503


def test_webhook_is_not_in_public_contract(client):
    assert URL not in client.get("/openapi.json").json()["paths"]


# --- configuration Alertmanager ---------------------------------------------

def test_alertmanager_config_is_consistent():
    cfg = yaml.safe_load((REPO / "alerts" / "alertmanager.yml").read_text(encoding="utf-8"))
    route = cfg["route"]
    assert route["group_by"] == ["alertname", "target_id", "type"]
    assert "status" not in route["group_by"] and "severity" not in route["group_by"]
    (receiver,) = cfg["receivers"]
    assert receiver["name"] == route["receiver"]
    (hook,) = receiver["webhook_configs"]
    assert hook["url"].endswith(URL)
    assert hook["send_resolved"] is True
    auth = hook["http_config"]["authorization"]
    assert auth["type"] == "Bearer" and "credentials_file" in auth and "credentials" not in auth


# --- lien notification -> incident selon l'heure (review M1 sur #51) --------

from datetime import datetime, timedelta, timezone  # noqa: E402
from uuid import uuid4  # noqa: E402

from aiops_api.services.notifications import IncidentSpan, choose_incident  # noqa: E402


def at(h: int, m: int = 0) -> datetime:
    return datetime(2026, 12, 20, h, m, tzinfo=timezone.utc)


OLD = IncidentSpan(uuid4(), opened_at=at(10), resolved_at=at(10, 10))
NEW = IncidentSpan(uuid4(), opened_at=at(11), resolved_at=None)


def test_delayed_notification_goes_to_the_episode_running_at_starts_at():
    assert choose_incident([NEW, OLD], at(10, 2)) == OLD.incident_id
    assert choose_incident([OLD, NEW], at(11, 5)) == NEW.incident_id


def test_notification_between_two_episodes_is_not_linked():
    assert choose_incident([OLD, NEW], at(10, 30)) is None


def test_notification_before_any_episode_is_not_linked():
    assert choose_incident([OLD, NEW], at(9, 59)) is None
    assert choose_incident([], at(10, 2)) is None


def test_alert_starting_just_after_resolution_stays_on_its_episode():
    assert choose_incident([OLD, NEW], at(10, 11)) == OLD.incident_id      # marge 2 min
    assert choose_incident([OLD], at(10, 13)) is None


def test_receipt_carries_alert_start_time(client, store):
    client.post(URL, json=message(alert(starts="2026-12-20T10:02:00Z")), headers=AUTH)
    (receipt,) = store.receipts.values()
    assert receipt.starts_at == at(10, 2)


# --- auto-relecture securite ----------------------------------------------------

@pytest.mark.parametrize("weak", ["t", "123", "short-token-15c", "   padded   "])
def test_short_token_is_refused_like_missing(client, store, monkeypatch, weak):
    monkeypatch.setenv("AIOPS_WEBHOOK_TOKEN", weak)
    r = client.post(URL, json=message(alert()), headers={"Authorization": f"Bearer {weak.strip()}"})
    assert r.status_code == 503
    assert store.receipts == {}


def test_too_many_alerts_in_one_message_is_refused(client, store):
    body = message(*[alert(fingerprint=f"f{i}") for i in range(1001)])
    assert client.post(URL, json=body, headers=AUTH).status_code == 422
    assert store.receipts == {}
    ok = message(*[alert(fingerprint=f"f{i}") for i in range(1000)])
    assert client.post(URL, json=ok, headers=AUTH).json() == {"received": 1000, "duplicates": 0}
