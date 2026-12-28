"""Moindre privilege cote PostgreSQL (issue #28), contre un VRAI PostgreSQL.

Chaque ecriture ou lecture interdite doit echouer avec l'erreur 42501 (InsufficientPrivilege).
Chaque droit accorde est aussi verifie : un test qui echouerait pour une autre raison
(table absente, faute de frappe) ne peut pas passer pour un refus.
Rien n'est garde : chaque instruction tourne dans une transaction annulee (ROLLBACK).

Saute si AIOPS_TEST_DATABASE_URL n'est pas defini (meme convention que test_postgres.py).
"""

import os

import pytest

ADMIN_URL = os.environ.get("AIOPS_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="AIOPS_TEST_DATABASE_URL not set")

if ADMIN_URL:
    import psycopg
    from psycopg import errors
    from psycopg.conninfo import make_conninfo

BASE_TABLES = ("targets", "features", "experiment_runs", "analysis_results", "incidents",
               "notifications", "incident_events", "cursors")
VIEWS = ("v_target_health", "v_results", "v_incidents", "v_incident_events")


def run_as(role: str, sql: str):
    """Execute sql sous `role` dans une transaction annulee ; renvoie les lignes eventuelles."""
    with psycopg.connect(make_conninfo(ADMIN_URL, options=f"-c role={role}")) as conn:
        try:
            cur = conn.execute(sql)
            return cur.fetchall() if cur.description else cur.rowcount
        finally:
            conn.rollback()


def denied(role: str, sql: str) -> None:
    with pytest.raises(errors.InsufficientPrivilege):
        run_as(role, sql)


# ---------- aiops_api (API + worker) ----------

API_DENIED = [
    "INSERT INTO analysis_results DEFAULT VALUES",
    "UPDATE analysis_results SET quality = quality WHERE false",
    "DELETE FROM analysis_results WHERE false",
    "INSERT INTO features DEFAULT VALUES",
    "UPDATE features SET target_id = target_id WHERE false",
    "DELETE FROM features WHERE false",
    "INSERT INTO targets DEFAULT VALUES",
    "UPDATE targets SET target_id = target_id WHERE false",
    "DELETE FROM incidents WHERE false",
    "TRUNCATE incidents",
    "UPDATE incident_events SET incident_id = incident_id WHERE false",
    "DELETE FROM incident_events WHERE false",
    "UPDATE notifications SET status = status WHERE false",
    "DELETE FROM notifications WHERE false",
    "DELETE FROM cursors WHERE false",
    "SELECT * FROM experiment_runs LIMIT 0",
    "INSERT INTO cursors (source, committed_until) VALUES ('etl', now())",      # RLS WITH CHECK
    "CREATE TABLE aiops_api_intrusion (i int)",
    "DROP TABLE incidents",
    "ALTER TABLE incidents ADD COLUMN x int",
    "CREATE ROLE intruder",
]


@pytest.mark.parametrize("sql", API_DENIED)
def test_api_role_is_denied(sql):
    denied("aiops_api", sql)


@pytest.mark.parametrize("sql", [
    "SELECT count(*) FROM targets", "SELECT count(*) FROM features",
    "SELECT count(*) FROM analysis_results", "SELECT count(*) FROM incidents",
    "SELECT count(*) FROM notifications", "SELECT count(*) FROM incident_events",
    "UPDATE incidents SET status = status WHERE false",
    "INSERT INTO cursors (source, committed_until) VALUES ('incident_worker', now()) "
    "ON CONFLICT (source) DO UPDATE SET committed_until = excluded.committed_until",
    *[f"SELECT count(*) FROM {v}" for v in VIEWS],
])
def test_api_role_keeps_what_it_needs(sql):
    run_as("aiops_api", sql)


def test_api_role_sees_and_changes_only_its_own_cursor():
    """RLS : les curseurs des autres (ETL) sont invisibles et ne peuvent pas etre modifies."""
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        admin.execute("INSERT INTO cursors (source, committed_until) VALUES ('etl_rbac_test', now()) "
                      "ON CONFLICT (source) DO NOTHING")
        try:
            assert run_as("aiops_api", "SELECT source FROM cursors WHERE source = 'etl_rbac_test'") == []
            assert run_as("aiops_api", "UPDATE cursors SET committed_until = now() "
                                        "WHERE source = 'etl_rbac_test'") == 0
        finally:
            admin.execute("DELETE FROM cursors WHERE source = 'etl_rbac_test'")


def test_api_role_cannot_move_its_cursor_to_another_source():
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        admin.execute("INSERT INTO cursors (source, committed_until) VALUES ('incident_worker', now()) "
                      "ON CONFLICT (source) DO NOTHING")
    denied("aiops_api", "UPDATE cursors SET source = 'etl' WHERE source = 'incident_worker'")


# ---------- aiops_grafana (lecture des vues seulement) ----------

@pytest.mark.parametrize("table", BASE_TABLES)
def test_grafana_cannot_read_base_tables(table):
    denied("aiops_grafana", f"SELECT * FROM {table} LIMIT 0")


@pytest.mark.parametrize("view", VIEWS)
def test_grafana_reads_views(view):
    run_as("aiops_grafana", f"SELECT count(*) FROM {view}")


@pytest.mark.parametrize("sql", [
    "INSERT INTO incidents DEFAULT VALUES",
    "UPDATE incidents SET status = status WHERE false",
    "DELETE FROM incidents WHERE false",
    "INSERT INTO notifications DEFAULT VALUES",
    "CREATE TABLE grafana_intrusion (i int)",
])
def test_grafana_cannot_write(sql):
    denied("aiops_grafana", sql)


@pytest.mark.parametrize("view", VIEWS)
def test_views_are_read_only_by_construction(view):
    """Les vues sont des jointures : PostgreSQL refuse toute ecriture, quel que soit le role."""
    with pytest.raises(errors.ObjectNotInPrerequisiteState):
        run_as("aiops_admin", f"DELETE FROM {view} WHERE false")


# ---------- aiops_ml (le moteur ML ne voit pas les incidents) ----------

@pytest.mark.parametrize("sql", [
    "SELECT * FROM incidents LIMIT 0",
    "SELECT * FROM notifications LIMIT 0",
    "SELECT * FROM incident_events LIMIT 0",
    "SELECT * FROM cursors LIMIT 0",
    "UPDATE features SET target_id = target_id WHERE false",
    "DELETE FROM analysis_results WHERE false",
])
def test_ml_role_is_denied(sql):
    denied("aiops_ml", sql)


def test_ml_role_keeps_what_it_needs():
    run_as("aiops_ml", "SELECT count(*) FROM features")
    run_as("aiops_ml", "UPDATE analysis_results SET quality = quality WHERE false")
