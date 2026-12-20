"""Tests contre un VRAI PostgreSQL (migrations M2 001 -> 005 + seed_targets).

Saute automatiquement si AIOPS_TEST_DATABASE_URL n'est pas defini.
Exemple : AIOPS_TEST_DATABASE_URL=postgresql://aiops_admin:...@localhost:5432/aiops

ATTENTION : vide incidents / incident_events / analysis_results / notifications.
A utiliser uniquement sur une base de TEST.

Le code applicatif se connecte avec le role aiops_api (SET ROLE), pour prouver
que les droits de la migration 003/005 suffisent.
"""

import os
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

ADMIN_URL = os.environ.get("AIOPS_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="AIOPS_TEST_DATABASE_URL not set")

if ADMIN_URL:
    import psycopg
    from psycopg.conninfo import make_conninfo

    from aiops_api.main import app
    from aiops_api.repositories.fixture_repository import SourceUnavailableError
    from aiops_api.repositories.postgres_incident_store import PostgresIncidentStore
    from aiops_api.repositories.postgres_repository import PostgresRepository
    from aiops_api.worker.incident_worker import IncidentWorker

    API_URL = make_conninfo(ADMIN_URL, options="-c role=aiops_api")
    GRAFANA_URL = make_conninfo(ADMIN_URL, options="-c role=aiops_grafana")

T0 = datetime(2026, 12, 18, 10, 0, tzinfo=timezone.utc)
KEY = ("s1.host", "anomaly:cpu_pct")


def window(m: int) -> datetime:
    return T0 + timedelta(minutes=m)


def now_for(m: int) -> datetime:
    return window(m) + timedelta(minutes=1, seconds=5)


@pytest.fixture
def admin():
    with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
        conn.execute("DELETE FROM incident_events")
        conn.execute("DELETE FROM notifications")
        conn.execute("DELETE FROM incidents")
        conn.execute("DELETE FROM analysis_results")
        conn.execute("DELETE FROM cursors WHERE source = 'incident_worker'")
        yield conn
        stop_all_workers()


def insert_anomaly(conn, m: int, flag: bool, target: str = "s1.host") -> None:
    conn.execute(
        """INSERT INTO analysis_results (result_id, target_id, window_end, future_ts,
               model_version, kind, metric, method, unit, quality, score, threshold,
               horizon_s, is_anomaly)
           VALUES (%s, %s, %s, %s, 'if-v1', 'anomaly', 'cpu_pct', 'isolation_forest', 'score',
                   'valid', %s, 0.5, 0, %s)""",
        (f"00000000-0000-4000-8000-{m:04d}{abs(hash(target)) % 10**8:08d}", target,
         window(m), window(m), 0.9 if flag else 0.1, flag),
    )


_WORKERS: list = []


def stop_all_workers() -> None:
    """Simule l'arret des processus : connexions fermees, verrou PostgreSQL libere."""
    while _WORKERS:
        _WORKERS.pop().store.close()


def new_worker(keep_others: bool = False) -> "IncidentWorker":
    """Nouveau worker ; par defaut les precedents sont arretes (= un vrai redemarrage)."""
    if not keep_others:
        stop_all_workers()
    repo = PostgresRepository(API_URL)
    worker = IncidentWorker(
        repo.list_results_for_window, PostgresIncidentStore(API_URL), probe=lambda t: "ok"
    )
    _WORKERS.append(worker)
    return worker


def db_incidents(conn) -> list[tuple]:
    return conn.execute(
        "SELECT status, normal_streak, last_normal_at, reopen_count FROM incidents"
    ).fetchall()


def db_events(conn) -> list[tuple]:
    return conn.execute(
        "SELECT ts, event, from_status, to_status FROM incident_events ORDER BY event_id"
    ).fetchall()


# --- lecture (API) ---------------------------------------------------------

def test_repository_reads_results_with_api_role(admin):
    insert_anomaly(admin, 0, True)
    insert_anomaly(admin, 1, False)
    repo = PostgresRepository(API_URL)
    assert repo.is_available()
    assert len(repo.list_results()) == 2
    (r,) = repo.list_results_for_window(window(1))
    assert r.is_anomaly is False and r.window_end == window(1)
    assert r.window_end.tzinfo is not None


def test_unreachable_database_is_503_never_an_empty_list():
    bad = PostgresRepository("postgresql://nobody@127.0.0.1:1/aiops", connect_timeout=1)
    assert not bad.is_available()
    with pytest.raises(SourceUnavailableError):
        bad.list_incidents()


def test_api_routes_read_postgres(admin, monkeypatch):
    insert_anomaly(admin, 0, True)
    new_worker().run_once(now_for(0))
    monkeypatch.setenv("AIOPS_DATABASE_URL", API_URL)
    client = TestClient(app)
    assert client.get("/ready").status_code == 200
    body = client.get("/api/v1/incidents", params={"status": "open"}).json()
    assert [i["target_id"] for i in body["items"]] == ["s1.host"]
    assert client.get("/api/v1/results").json()["items"][0]["is_anomaly"] is True

    monkeypatch.setenv("AIOPS_DATABASE_URL", "postgresql://nobody@127.0.0.1:1/aiops")
    assert client.get("/ready").status_code == 503
    assert client.get("/api/v1/incidents").status_code == 503


# --- ecriture (worker) -----------------------------------------------------

def test_full_lifecycle_is_persisted(admin):
    insert_anomaly(admin, 0, True)
    for m in (1, 2, 3):
        insert_anomaly(admin, m, False)
    w = new_worker()
    assert w.run_once(now_for(0)) == [(KEY, "opened")]
    w.run_once(now_for(1))
    w.run_once(now_for(2))
    assert w.run_once(now_for(3)) == [(KEY, "resolved")]

    assert db_incidents(admin) == [("resolved", 3, window(3), 0)]
    assert [(e[1], e[2], e[3]) for e in db_events(admin)] == [
        ("opened", "none", "open"),
        ("updated", "open", "open"),
        ("updated", "open", "open"),
        ("resolved", "open", "resolved"),
    ]
    cursor = admin.execute(
        "SELECT committed_until FROM cursors WHERE source = 'incident_worker'"
    ).fetchone()
    assert cursor == (window(3),)


def test_restart_keeps_streak_and_never_replays(admin):
    insert_anomaly(admin, 0, True)
    insert_anomaly(admin, 1, False)
    w1 = new_worker()
    w1.run_once(now_for(0))
    w1.run_once(now_for(1))
    assert db_incidents(admin) == [("open", 1, window(1), 0)]

    w2 = new_worker()                              # "redemarrage"
    assert w2.run_once(now_for(1)) == []           # fenetre deja traitee
    assert len(db_events(admin)) == 2

    insert_anomaly(admin, 2, False)
    insert_anomaly(admin, 3, False)
    w2.run_once(now_for(2))
    assert w2.run_once(now_for(3)) == [(KEY, "resolved")]


def test_restart_then_relapse_reopens_same_incident(admin):
    insert_anomaly(admin, 0, True)
    for m in (1, 2, 3):
        insert_anomaly(admin, m, False)
    w1 = new_worker()
    for m in range(4):
        w1.run_once(now_for(m))

    insert_anomaly(admin, 4, False)                    # le ML ecrit chaque minute
    insert_anomaly(admin, 5, True)
    assert new_worker().run_once(now_for(5)) == [(KEY, "reopened")]
    rows = admin.execute("SELECT status, reopen_count, resolved_at FROM incidents").fetchall()
    assert rows == [("open", 1, None)]


def test_failed_window_is_fully_rolled_back(admin):
    insert_anomaly(admin, 0, True, "s1.host")
    insert_anomaly(admin, 0, True, "s2.host")

    def broken(target_id: str):
        if target_id == "s2.host":
            raise RuntimeError("probe crashed")
        return "ok"

    w = new_worker()
    w.probe = broken
    with pytest.raises(RuntimeError):
        w.run_once(now_for(0))
    assert db_incidents(admin) == []
    assert db_events(admin) == []

    w.probe = lambda t: "ok"
    w.run_once(now_for(0))
    assert len(db_incidents(admin)) == 2


def test_one_active_incident_per_target_and_type_is_enforced_by_db(admin):
    insert_anomaly(admin, 0, True)
    new_worker().run_once(now_for(0))
    with pytest.raises(psycopg.errors.UniqueViolation):
        admin.execute(
            """INSERT INTO incidents (incident_id, target_id, type, severity, status, reason,
                   opened_at, updated_at)
               VALUES (gen_random_uuid(), 's1.host', 'anomaly:cpu_pct', 'warning', 'open',
                       'x', now(), now())"""
        )


# --- droits ------------------------------------------------------------------

def test_grafana_reads_views_but_cannot_write(admin):
    insert_anomaly(admin, 0, True)
    new_worker().run_once(now_for(0))
    with psycopg.connect(GRAFANA_URL, autocommit=True) as g:
        assert g.execute("SELECT count(*) FROM v_incident_events").fetchone() == (1,)
        assert g.execute("SELECT count(*) FROM v_incidents").fetchone() == (1,)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            g.execute("UPDATE incidents SET reason = 'hack'")



def test_restart_after_downtime_catches_up_missed_windows(admin):
    insert_anomaly(admin, 0, False)
    new_worker().run_once(now_for(0))
    for m, flag in ((1, True), (2, False), (3, False)):
        insert_anomaly(admin, m, flag)

    changes = new_worker().run_once(now_for(3))   # redemarrage apres 3 minutes d'arret
    assert changes[0] == (KEY, "opened")
    assert [(e[0], e[1]) for e in db_events(admin)][0] == (window(1), "opened")
    cursor = admin.execute(
        "SELECT committed_until FROM cursors WHERE source = 'incident_worker'"
    ).fetchone()
    assert cursor == (window(3),)


# --- auto-relecture : un seul worker (verrou PostgreSQL) + API filtree en SQL ----

def test_only_one_worker_can_run_at_a_time(admin):
    from aiops_api.repositories.incident_store import WorkerLockError

    insert_anomaly(admin, 0, True)
    first = new_worker()
    second = new_worker(keep_others=True)              # lance par erreur en parallele
    assert first.run_once(now_for(0)) == [(KEY, "opened")]
    with pytest.raises(WorkerLockError):
        second.run_once(now_for(0))                    # standby : n'ecrit rien
    assert len(db_events(admin)) == 1

    first.store.close()                                # le 1er s'arrete : verrou libere
    insert_anomaly(admin, 1, True)
    assert second.run_once(now_for(1)) == [(KEY, "updated")]   # le 2e prend le relais


def test_api_filters_and_limits_in_sql(admin, monkeypatch):
    for m in range(5):
        insert_anomaly(admin, m, m % 2 == 0)
    insert_anomaly(admin, 0, True, "s2.host")
    repo = PostgresRepository(API_URL)
    rows = repo.query_results(target_id="s1.host", kind="anomaly", limit=2)
    assert [r.window_end for r in rows] == [window(4), window(3)]       # plus recents d'abord
    assert repo.query_results(target_id=None, kind="forecast", limit=10) == []
    assert len(repo.query_results(target_id=None, kind=None, limit=100)) == 6

    monkeypatch.setenv("AIOPS_DATABASE_URL", API_URL)
    body = TestClient(app).get("/api/v1/results", params={"target_id": "s2.host"}).json()
    assert [i["target_id"] for i in body["items"]] == ["s2.host"]


def test_first_start_with_late_ml_does_not_skip_the_first_window(admin):
    """Review M1 sur #48, contre PostgreSQL : aucun curseur, resultat ML en retard."""
    w = new_worker()
    assert w.run_once(now_for(0)) == []                # rien d'ecrit encore pour la fenetre 0
    insert_anomaly(admin, 0, True)                     # le ML ecrit en retard
    assert w.run_once(now_for(1)) == [(KEY, "opened")]
    assert [(e[0], e[1]) for e in db_events(admin)] == [(window(0), "opened")]
    cursor = admin.execute(
        "SELECT committed_until FROM cursors WHERE source = 'incident_worker'"
    ).fetchone()
    assert cursor == (window(0),)


def test_relapse_during_catch_up_reopens_after_long_downtime(admin):
    """Review M1 sur #48, contre PostgreSQL : chargement relatif a la 1re fenetre rattrapee."""
    insert_anomaly(admin, 0, True)
    for m in (1, 2, 3):
        insert_anomaly(admin, m, False)
    w1 = new_worker()
    for m in range(4):
        w1.run_once(now_for(m))
    for m in range(4, 34):
        insert_anomaly(admin, m, True)
    changes = new_worker().run_once(now_for(33))       # redemarrage 30 min plus tard
    assert changes[0] == (KEY, "reopened")
    rows = admin.execute("SELECT status, reopen_count FROM incidents").fetchall()
    assert rows == [("open", 1)]
