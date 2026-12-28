"""Connexions PostgreSQL robustes aux coupures reseau silencieuses (aiops_api.repositories.pg_resilience).

Preuve de bout en bout (root + iptables, hors CI) : scripts/m4/netsplit_check.py
  avant : requete du worker bloquee > 150 s, verrou jamais repris ; apres : erreur ~30 s, verrou repris ~35 s.
"""

import os

import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from aiops_api.repositories.pg_resilience import CLIENT_TCP, resilient_conninfo
from aiops_api.repositories.postgres_incident_store import (
    WORKER_STATEMENT_TIMEOUT_MS,
    PostgresIncidentStore,
)
from aiops_api.repositories.postgres_repository import API_STATEMENT_TIMEOUT_MS, PostgresRepository

URL = "postgresql://aiops_api_svc:p%40ss@postgres:5432/aiops"


def test_client_keepalive_and_user_timeout_are_added():
    d = conninfo_to_dict(resilient_conninfo(URL, 30_000))
    for key, value in CLIENT_TCP.items():
        assert d[key] == str(value), key
    assert d["password"] == "p@ss" and d["user"] == "aiops_api_svc" and d["dbname"] == "aiops"


def test_server_side_settings_and_statement_timeout_are_added():
    opts = conninfo_to_dict(resilient_conninfo(URL, 30_000))["options"]
    for setting in ("tcp_keepalives_idle=30", "tcp_keepalives_count=3", "tcp_user_timeout=30000",
                    "statement_timeout=30000"):
        assert f"-c {setting}" in opts


def test_existing_options_are_kept_and_win():
    """Le role choisi (tests, outils) est garde, et une valeur fournie garde la priorite."""
    conninfo = make_conninfo(URL, options="-c role=aiops_api -c statement_timeout=5000", keepalives_idle=99)
    d = conninfo_to_dict(resilient_conninfo(conninfo, 30_000))
    assert "-c role=aiops_api" in d["options"]
    assert d["options"].rindex("statement_timeout=5000") > d["options"].rindex("statement_timeout=30000")
    assert d["keepalives_idle"] == "99"


def test_keyword_value_conninfo_is_supported():
    d = conninfo_to_dict(resilient_conninfo("host=postgres dbname=aiops user=u password=x", 10_000))
    assert d["host"] == "postgres" and d["keepalives"] == "1" and "statement_timeout=10000" in d["options"]


@pytest.mark.parametrize("bad", [0, -1])
def test_statement_timeout_must_be_positive(bad):
    with pytest.raises(ValueError):
        resilient_conninfo(URL, bad)


def test_worker_and_api_use_resilient_connections():
    assert "tcp_user_timeout" in conninfo_to_dict(PostgresIncidentStore(URL).conninfo)
    assert "tcp_user_timeout" in conninfo_to_dict(PostgresRepository(URL).conninfo)
    assert WORKER_STATEMENT_TIMEOUT_MS == 30_000 and API_STATEMENT_TIMEOUT_MS == 10_000


ADMIN_URL = os.environ.get("AIOPS_TEST_DATABASE_URL")


@pytest.mark.skipif(not ADMIN_URL, reason="AIOPS_TEST_DATABASE_URL not set")
def test_real_session_gets_the_settings_and_keeps_the_role():
    store = PostgresIncidentStore(make_conninfo(ADMIN_URL, options="-c role=aiops_api"))
    try:
        conn = store._connection()

        def show(name: str) -> str:
            return conn.execute(f"SHOW {name}").fetchone()[name]

        assert conn.execute("SELECT current_user AS u").fetchone()["u"] == "aiops_api"
        assert show("statement_timeout") == "30s"
        assert show("tcp_keepalives_idle") == "30"
        assert show("tcp_keepalives_count") == "3"
        assert show("tcp_user_timeout") == "30000"   # affiche en ms
    finally:
        store.close()
