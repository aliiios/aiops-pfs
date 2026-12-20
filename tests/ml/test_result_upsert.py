import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ml.src.repository import PostgresRepository

ROOT = Path(__file__).resolve().parents[2]


def make_result():
    path = ROOT / "contracts/fixtures/ml/anomaly_valid.json"

    return json.loads(path.read_text())


@pytest.fixture
def repository():
    connection = MagicMock()
    cursor = connection.cursor.return_value.__enter__.return_value
    cursor.rowcount = 1

    return PostgresRepository(connection), cursor


def test_upsert_one_result(repository):
    repo, cursor = repository

    result = make_result()

    assert repo.upsert_results([result]) == 1

    cursor.execute.assert_called_once()

    query, parameters = cursor.execute.call_args.args

    assert "INSERT INTO public.analysis_results" in query
    assert parameters == result


def test_conflict_identity(repository):
    repo, cursor = repository

    repo.upsert_results([make_result()])

    query = cursor.execute.call_args.args[0]

    conflict = query.split("ON CONFLICT", 1)[1]
    conflict = conflict.split("DO UPDATE", 1)[0]

    for field in (
        "target_id",
        "window_end",
        "model_version",
        "kind",
        "metric",
        "method",
        "horizon_s",
    ):
        assert field in conflict


def test_quality_protection_sql(repository):
    repo, cursor = repository

    repo.upsert_results([make_result()])

    query = cursor.execute.call_args.args[0]

    assert "CASE EXCLUDED.quality" in query
    assert "CASE stored.quality" in query
    assert "WHEN 'valid' THEN 2" in query
    assert "WHEN 'partial' THEN 1" in query
    assert ">=" in query


def test_result_identity_preserved(repository):
    repo, cursor = repository

    repo.upsert_results([make_result()])

    query = cursor.execute.call_args.args[0]

    update = query.split("DO UPDATE SET", 1)[1]

    assert "result_id =" not in update
    assert "created_at =" not in update


def test_unchanged_result_sql(repository):
    repo, cursor = repository

    repo.upsert_results([make_result()])

    query = cursor.execute.call_args.args[0]

    assert "IS DISTINCT FROM" in query


def test_multiple_results(repository):
    repo, cursor = repository

    first = make_result()

    second = make_result()
    second["target_id"] = "s1.host"
    second["result_id"] = "00000000-0000-4000-8000-000000000099"

    assert repo.upsert_results([first, second]) == 2

    assert cursor.execute.call_count == 2


def test_no_change_reported(repository):
    repo, cursor = repository

    cursor.rowcount = 0

    assert repo.upsert_results([make_result()]) == 0


def test_empty_batch(repository):
    repo, cursor = repository

    assert repo.upsert_results([]) == 0

    cursor.execute.assert_not_called()


def test_repository_does_not_commit(repository):
    repo, _ = repository

    repo.upsert_results([make_result()])

    repo.connection.commit.assert_not_called()


def test_database_failure_propagated(repository):
    repo, cursor = repository

    cursor.execute.side_effect = RuntimeError("Database unavailable")

    with pytest.raises(RuntimeError, match="Database unavailable"):
        repo.upsert_results([make_result()])

    repo.connection.commit.assert_not_called()
