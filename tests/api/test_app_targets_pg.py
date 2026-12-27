"""Catalogue des applications (table targets de M2), lu avec le role reel de l'API.
Saute si AIOPS_TEST_DATABASE_URL n'est pas defini (meme convention que test_postgres.py)."""

import os

import pytest

ADMIN_URL = os.environ.get("AIOPS_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="AIOPS_TEST_DATABASE_URL not set")


def test_api_role_reads_enabled_applications_only():
    import psycopg
    from psycopg.conninfo import make_conninfo

    from aiops_api.repositories.postgres_repository import PostgresRepository

    with psycopg.connect(ADMIN_URL) as admin:
        expected = {r[0] for r in admin.execute(
            "SELECT target_id FROM targets WHERE enabled AND kind <> 'host'")}
        hosts = {r[0] for r in admin.execute("SELECT target_id FROM targets WHERE kind = 'host'")}
    repo = PostgresRepository(make_conninfo(ADMIN_URL, options="-c role=aiops_api"))
    found = repo.list_app_targets()
    assert found == expected and found and not (found & hosts)
