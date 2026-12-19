from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from psycopg.rows import dict_row

from ml.src.repository import PostgresRepository

NOW = datetime(2026, 12, 19, 18, 0, tzinfo=UTC)


@pytest.fixture
def repository():
    connection = MagicMock()
    cursor = connection.cursor.return_value.__enter__.return_value

    return PostgresRepository(connection), cursor


def make_row(timestamp=NOW, quality="valid"):
    return {
        "target_id": "s3.host",
        "window_end": timestamp,
        "ingested_at": timestamp + timedelta(seconds=20),
        "cpu_pct": 25.0,
        "quality": quality,
        "counts": {"cpu_pct": 4},
    }


def test_fetch_enabled_targets(repository):
    repo, cursor = repository

    cursor.fetchall.return_value = [
        {"target_id": "s1.host"},
        {"target_id": "s3.lab-api"},
    ]

    assert repo.fetch_enabled_targets() == [
        "s1.host",
        "s3.lab-api",
    ]

    repo.connection.cursor.assert_called_once_with(row_factory=dict_row)

    query = cursor.execute.call_args.args[0]

    assert "WHERE enabled" in query
    assert "ORDER BY target_id" in query


def test_fetch_windows(repository):
    repo, cursor = repository

    cursor.fetchall.return_value = [
        make_row(),
        make_row(quality="partial"),
    ]

    results = repo.fetch_windows(NOW)

    assert len(results) == 2
    assert results[0]["quality"] == "valid"
    assert results[1]["quality"] == "partial"

    query, parameters = cursor.execute.call_args.args

    assert "f.window_end = %s" in query
    assert "t.enabled" in query
    assert parameters == (NOW,)


def test_fetch_history(repository):
    repo, cursor = repository

    cursor.fetchall.return_value = [
        make_row(NOW - timedelta(minutes=5)),
        make_row(NOW - timedelta(minutes=1)),
    ]

    results = repo.fetch_history(
        "s3.host",
        NOW,
        previous_samples=5,
    )

    assert len(results) == 2

    query, parameters = cursor.execute.call_args.args

    assert "f.target_id = %s" in query
    assert "f.window_end >= %s" in query
    assert "f.window_end < %s" in query
    assert "ORDER BY f.window_end ASC" in query

    assert parameters == (
        "s3.host",
        NOW - timedelta(minutes=5),
        NOW,
    )


def test_database_timestamps_normalized(repository):
    repo, cursor = repository

    offset = timezone(timedelta(hours=1))
    row = make_row(NOW.astimezone(offset))

    cursor.fetchall.return_value = [row]

    result = repo.fetch_windows(NOW)[0]

    assert result["window_end"] == NOW
    assert result["window_end"].tzinfo is UTC
    assert result["ingested_at"].tzinfo is UTC

    assert row["window_end"].tzinfo == offset


def test_empty_results(repository):
    repo, cursor = repository

    cursor.fetchall.return_value = []

    assert repo.fetch_enabled_targets() == []
    assert repo.fetch_windows(NOW) == []

    assert (
        repo.fetch_history(
            "s3.host",
            NOW,
            previous_samples=5,
        )
        == []
    )


@pytest.mark.parametrize(
    "invalid_time",
    [
        NOW.replace(tzinfo=None),
        NOW.replace(second=15),
        NOW.astimezone(timezone(timedelta(hours=1))),
    ],
)
def test_invalid_window_rejected(repository, invalid_time):
    repo, cursor = repository

    with pytest.raises(ValueError):
        repo.fetch_windows(invalid_time)

    with pytest.raises(ValueError):
        repo.fetch_history(
            "s3.host",
            invalid_time,
            previous_samples=5,
        )

    cursor.execute.assert_not_called()


@pytest.mark.parametrize("size", [0, -1])
def test_invalid_history_size(repository, size):
    repo, cursor = repository

    with pytest.raises(ValueError):
        repo.fetch_history(
            "s3.host",
            NOW,
            previous_samples=size,
        )

    cursor.execute.assert_not_called()
