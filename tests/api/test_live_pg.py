"""Vues /api/v1/live et /api/v1/history contre un VRAI PostgreSQL, avec le role aiops_api.

Saute si AIOPS_TEST_DATABASE_URL n'est pas defini. ATTENTION : vide incidents, notifications,
analysis_results et les mesures des 8 derniers jours de la table features. Base de TEST uniquement.

Scenario rejoue (heure relative a maintenant) :
  - s3.lab-api : CPU a 99 % pendant 4 minutes, le ML le juge anormal (isolation_forest) alors que la
    methode "static" dit normal -> la vue doit suivre la priorite du worker ;
  - une minute sans mesure -> un trou (None), jamais 0 ;
  - un incident ouvert et sa notification "firing" ; un ancien incident resolu de 5 minutes.
"""

import json
import os
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

ADMIN_URL = os.environ.get("AIOPS_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="AIOPS_TEST_DATABASE_URL not set")

if ADMIN_URL:
    import psycopg
    from aiops_api.main import app
    from psycopg.conninfo import make_conninfo

    API_URL = make_conninfo(ADMIN_URL, options="-c role=aiops_api")

T = "s3.lab-api"


@pytest.fixture
def seeded(monkeypatch):
    with psycopg.connect(ADMIN_URL, autocommit=True) as c:
        for table in ("incident_events", "notifications", "incidents", "analysis_results"):
            c.execute(f"DELETE FROM {table}")
        c.execute("DELETE FROM cursors WHERE source = 'incident_worker'")
        c.execute("DELETE FROM features WHERE window_end > now() - interval '8 days'")
        now = c.execute("SELECT date_trunc('minute', now()) AS n").fetchone()[0]
        last = now - timedelta(minutes=1)
        rows = []
        for m in range(1, 31):
            w = now - timedelta(minutes=m)
            if m == 10:
                continue  # minute manquante
            hot = m <= 4
            rows.append((T, w, 99.0 if hot else 1.0, 6.0, None, 2.0, 0.0, 1, "valid"))
            rows.append(("s1.host", w, 0.5, 2.0, 6.0, None, None, None, "valid"))
        c.cursor().executemany(
            "INSERT INTO features (target_id, window_end, cpu_pct, ram_pct, disk_pct, latency_ms, err_pct,"
            " availability, quality) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)", rows)
        res = []
        for m in range(1, 31):
            w = now - timedelta(minutes=m)
            for method, flag in (("static", False), ("isolation_forest", m <= 4)):
                res.append((uuid.uuid4(), T, w, w, "v1", "anomaly", "cpu_pct", method, "score", "valid",
                            2.0 if flag else 0.5, 1.0, 0, flag))  # coherent : is_anomaly = score >= seuil
        c.cursor().executemany(
            "INSERT INTO analysis_results (result_id, target_id, window_end, future_ts, model_version, kind,"
            " metric, method, unit, quality, score, threshold, horizon_s, is_anomaly)"
            " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", res)
        open_id, old_id = uuid.uuid4(), uuid.uuid4()
        c.execute(
            "INSERT INTO incidents (incident_id, target_id, type, severity, status, reason, opened_at, updated_at,"
            " resolved_at, reopen_count, flapping) VALUES"
            " (%s,%s,'anomaly:cpu_pct','warning','open','abnormal_detected',%s,%s,NULL,0,false),"
            " (%s,%s,'availability','critical','resolved','recovered',%s,%s,%s,0,false)",
            (open_id, T, now - timedelta(minutes=2), now - timedelta(minutes=2),
             old_id, T, now - timedelta(days=2), now - timedelta(days=2, minutes=-5),
             now - timedelta(days=2, minutes=-5)))
        payload = {"alert": {"labels": {"alertname": "AIOpsIncidentActive", "target_id": T,
                                        "type": "anomaly:cpu_pct", "severity": "warning"}}}
        c.execute("INSERT INTO notifications (receipt_key, incident_id, alert_key, status, received_at, payload)"
                  " VALUES (%s,%s,'k','firing',%s,%s)",
                  (str(uuid.uuid4()), open_id, now - timedelta(minutes=1), json.dumps(payload)))
        c.execute("INSERT INTO cursors (source, committed_until) VALUES ('incident_worker', %s)", (last,))
    monkeypatch.setenv("AIOPS_DATABASE_URL", API_URL)
    from aiops_api.routes import live as live_routes
    from aiops_api.services.topology import TopologyService

    monkeypatch.setattr(live_routes, "_topology", TopologyService())  # cache neuf pour chaque test
    yield {"now": now, "open_id": str(open_id)}
    with psycopg.connect(ADMIN_URL, autocommit=True) as c:
        for table in ("incident_events", "notifications", "incidents", "analysis_results"):
            c.execute(f"DELETE FROM {table}")
        c.execute("DELETE FROM cursors WHERE source = 'incident_worker'")
        c.execute("DELETE FROM features WHERE window_end > now() - interval '8 days'")


def api():
    return TestClient(app, headers={"Authorization": "Bearer " + "r" * 32})


def test_live_snapshot_tells_what_is_happening(seeded):
    r = api().get("/api/v1/live")
    assert r.status_code == 200, r.text
    body = r.json()
    stages = {s["key"]: s for s in body["pipeline"]}
    assert stages["collect"]["freshness"] == "fresh"
    assert stages["ml"]["freshness"] == "fresh"
    assert stages["worker"]["freshness"] == "fresh"
    assert stages["alerting"]["freshness"] == "fresh"

    lab = next(t for t in body["targets"] if t["target_id"] == T)
    assert lab["values"]["cpu_pct"] == 99.0
    cpu = next(d for d in lab["ml"] if d["metric"] == "cpu_pct")
    assert (cpu["decision"], cpu["method"]) == ("anomaly", "isolation_forest")  # priorite du worker
    assert next(d for d in lab["ml"] if d["metric"] == "ram_pct")["decision"] == "missing"
    assert lab["incident"]["incident_id"] == seeded["open_id"]

    series = {p["t"][:16]: p["v"] for p in lab["series"]["cpu_pct"]}
    hole = (seeded["now"] - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M")
    assert series[hole] is None  # minute manquante : trou, pas zero
    assert len(lab["series"]["cpu_pct"]) == 60

    kinds = [e["kind"] for e in body["events"]]
    assert kinds[:2] == ["notification_firing", "incident_opened"]
    assert "incident_resolved" in kinds


def test_history_aggregates_without_inventing_data(seeded):
    r = api().get("/api/v1/history", params={"target_id": T, "hours": 1})
    assert r.status_code == 200, r.text
    h = r.json()
    assert h["step_s"] == 60
    assert h["stats"]["minutes_received"] == 29          # 30 minutes moins le trou
    assert h["stats"]["minutes_valid"] == 29
    assert h["stats"]["anomaly_minutes"] == 4            # decision isolation_forest, pas "static"
    assert h["stats"]["incidents"] == 1 and h["stats"]["incidents_resolved"] == 0
    assert h["stats"]["notifications"] == 1
    assert max(p["cpu_max"] for p in h["points"]) == 99.0
    assert sum(a["anomaly"] for a in h["anomalies"]) == 4

    week = api().get("/api/v1/history", params={"target_id": T, "hours": 168}).json()
    assert len(week["points"]) <= 360 and week["step_s"] % 60 == 0
    assert week["stats"]["incidents"] == 2
    assert week["stats"]["mean_incident_duration_s"] == 300.0


def test_history_zoom_on_a_past_incident(seeded):
    until = (seeded["now"] - timedelta(days=2) + timedelta(minutes=30)).isoformat()
    h = api().get("/api/v1/history", params={"target_id": T, "hours": 1, "until": until}).json()
    assert [i["type"] for i in h["incidents"]] == ["availability"]
    assert h["end"].startswith((seeded["now"] - timedelta(days=2) + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M"))
    assert h["stats"]["minutes_expected"] == 60          # periode passee : toutes les minutes sont dues


def test_history_unknown_target_is_404(seeded):
    assert api().get("/api/v1/history", params={"target_id": "nope", "hours": 1}).status_code == 404


def test_views_open_read_only_transactions():
    """Les deux vues ouvrent une transaction en lecture seule : aucune ecriture possible par erreur."""
    import inspect

    from aiops_api.repositories import live_queries

    for fn in (live_queries.live_rows, live_queries.history_rows):
        assert "conn.read_only = True" in inspect.getsource(fn)


def test_topology_counts_the_pipeline_tables(seeded):
    r = api().get("/api/v1/topology")
    assert r.status_code == 200, r.text
    db = r.json()["database"]
    assert db["reachable"] is True
    assert db["features_last_hour"] == 58                # 29 minutes x 2 cibles
    assert db["incidents_active"] == 1 and db["incidents_7d"] == 2
    assert db["notifications_24h"] == 1
    assert db["worker_cursor"].startswith((seeded["now"] - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M"))


def test_episodes_follow_the_cpu_fault_through_the_chain(seeded):
    r = api().get("/api/v1/episodes", params={"days": 7})
    assert r.status_code == 200, r.text
    body = r.json()
    observed = [e for e in body["episodes"] if e["kind"] != "incident_only"]
    (ep,) = observed                                      # 4 minutes a 99 % au lieu de 1 %
    assert (ep["target_id"], ep["kind"], ep["minutes"]) == (T, "cpu_pct", 4)
    assert ep["ml"]["method"] == "isolation_forest"       # priorite du worker, pas "static"
    assert ep["incident"]["incident_id"] == seeded["open_id"]
    assert ep["incident"]["notified_at"] is not None and ep["incident"]["resolved_at"] is None
    only = [e for e in body["episodes"] if e["kind"] == "incident_only"]
    assert [e["incident"]["type"] for e in only] == ["availability"]  # aucune mesure il y a 2 jours
    s = body["summary"]
    assert (s["episodes"], s["detected_by_ml"], s["with_incident"], s["notified"], s["resolved"]) == (1, 1, 1, 1, 0)
    assert s["incidents_without_episode"] == 1
    assert body["baselines"][T]["cpu_pct"] == 1.0


def test_new_views_open_read_only_transactions():
    import inspect

    from aiops_api.repositories import live_queries

    for fn in (live_queries.db_stats, live_queries.episode_rows):
        assert "conn.read_only = True" in inspect.getsource(fn)


def test_review_113_coverage_global_signal_and_pending_notification(seeded):
    """Revue M2/M3 de #113 : couverture <= 100 % meme si W est deja en base, Isolation Forest seul
    expose a part, incident sans notification = attente (jamais "recue")."""
    now = seeded["now"]
    with psycopg.connect(ADMIN_URL, autocommit=True) as c:
        # la fenetre de la minute en cours est deja ecrite (ETL en avance sur le delai de 30 s)
        c.execute("INSERT INTO features (target_id, window_end, cpu_pct, ram_pct, disk_pct, quality)"
                  " VALUES ('s1.host', %s, 0.5, 2.0, 6.0, 'valid')", (now,))
        c.execute("INSERT INTO analysis_results (result_id, target_id, window_end, future_ts, model_version,"
                  " kind, metric, method, unit, quality, score, threshold, horizon_s, is_anomaly)"
                  " VALUES (%s,'s1.host',%s,%s,'v1','anomaly','multivariate','isolation_forest','score',"
                  " 'valid',2.0,1.0,0,true)", (uuid.uuid4(), now - timedelta(minutes=1), now - timedelta(minutes=1)))
        c.execute("INSERT INTO incidents (incident_id, target_id, type, severity, status, reason, opened_at,"
                  " updated_at, reopen_count, flapping) VALUES (%s,'s1.host','anomaly:multivariate','warning',"
                  " 'open','abnormal_detected',now() - interval '30 seconds',now(),0,false)", (uuid.uuid4(),))
    h = api().get("/api/v1/history", params={"target_id": "s1.host", "hours": 1}).json()
    assert h["stats"]["minutes_received"] <= h["stats"]["minutes_expected"]
    assert h["stats"]["minutes_received"] in (29, 30)  # W comptee seulement une fois due

    body = api().get("/api/v1/live").json()
    host = next(t for t in body["targets"] if t["target_id"] == "s1.host")
    assert (host["ml_global"]["decision"], host["ml_global"]["method"]) == ("anomaly", "isolation_forest")
    assert all(d["decision"] == "missing" for d in host["ml"])  # jamais recopie par metrique
    assert host["incident"]["notification"] == "pending" and host["incident"]["notified_at"] is None
    lab = next(t for t in body["targets"] if t["target_id"] == T)
    assert lab["incident"]["notification"] == "received" and lab["incident"]["notified_at"] is not None
    alerting = next(s for s in body["pipeline"] if s["key"] == "alerting")
    assert alerting["freshness"] == "late"
    assert alerting["detail"] == ("2 incidents actifs : 1 notifié(s), "
                                  "1 en attente de notification (délai normal 3 min)")


@pytest.mark.parametrize("old_firing,new_firing,expected", [
    (True, False, "pending"),    # ancien firing de la 1re ouverture : ne compte pas apres la reouverture
    (False, False, "pending"),   # aucun firing : attente depuis la reouverture, pas retard immediat
    (True, True, "received"),    # firing recu apres la reouverture
])
def test_review_113_reopened_incident_uses_the_last_opening(seeded, old_firing, new_firing, expected):
    """Revue M2 : ouverture a -9 min, resolution a -6 min, reouverture a la minute courante (cooldown)."""
    now = seeded["now"]
    iid = uuid.uuid4()
    with psycopg.connect(ADMIN_URL, autocommit=True) as c:
        c.execute("INSERT INTO incidents (incident_id, target_id, type, severity, status, reason, opened_at,"
                  " updated_at, reopen_count, flapping) VALUES (%s,'s1.host','anomaly:cpu_pct','warning',"
                  " 'open','relapse_during_cooldown',%s,%s,1,false)",
                  (iid, now - timedelta(minutes=9), now))
        for minutes, event, frm, to in ((9, "opened", "none", "open"), (6, "resolved", "open", "resolved"),
                                        (0, "reopened", "resolved", "open")):
            c.execute("INSERT INTO incident_events (incident_id, ts, event, from_status, to_status, reason)"
                      " VALUES (%s,%s,%s,%s,%s,'test')", (iid, now - timedelta(minutes=minutes), event, frm, to))
        payload = '{"alert": {"labels": {"alertname": "AIOpsIncidentActive"}}}'
        if old_firing:
            c.execute("INSERT INTO notifications (receipt_key, incident_id, alert_key, status, received_at,"
                      " payload) VALUES (%s,%s,'k-old','firing',%s,%s::jsonb)",
                      (str(uuid.uuid4()), iid, now - timedelta(minutes=8), payload))
        if new_firing:
            c.execute("INSERT INTO notifications (receipt_key, incident_id, alert_key, status, received_at,"
                      " payload) VALUES (%s,%s,'k-new','firing',now(),%s::jsonb)",
                      (str(uuid.uuid4()), iid, payload))
    body = api().get("/api/v1/live").json()
    host = next(t for t in body["targets"] if t["target_id"] == "s1.host")
    inc = host["incident"]
    assert inc["notification"] == expected
    assert inc["last_opened_at"].startswith(now.strftime("%Y-%m-%dT%H:%M"))
    assert inc["opened_at"].startswith((now - timedelta(minutes=9)).strftime("%Y-%m-%dT%H:%M"))
