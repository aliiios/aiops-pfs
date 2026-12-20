import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest

from ml.src.config import load_baseline_config
from ml.src.engine import InferenceEngine
from ml.src.forecasting import load_forecast_config
from ml.src.input_validation import validate_feature_window
from ml.src.repository import PostgresRepository
from ml.src.worker import run_window

ROOT = Path(__file__).resolve().parents[2]

NOW = datetime(2026, 12, 19, 18, 0, tzinfo=UTC)

pytestmark = pytest.mark.skipif(
    os.getenv("AIOPS_RUN_POSTGRES_TESTS") != "1",
    reason="Run tests/ml/run_postgres_integration.sh",
)


@pytest.fixture
def repository():
    with psycopg.connect(
        host="127.0.0.1",
        port=int(os.environ["AIOPS_ML_TEST_DB_PORT"]),
        dbname="aiops",
        user="aiops_ml_test",
        password=os.environ["AIOPS_ML_TEST_DB_PASSWORD"],
        connect_timeout=5,
    ) as connection:
        try:
            connection.execute("SET TIME ZONE 'Africa/Casablanca'")

            yield PostgresRepository(connection)

        finally:
            connection.rollback()


@pytest.fixture
def engine():
    return InferenceEngine(
        baseline_config=load_baseline_config(ROOT / "ml/configs/baselines.json"),
        forecast_config=load_forecast_config(ROOT / "ml/configs/forecast.json"),
        forecast_model_version="forecast-dev-v1",
        mad_models={},
        if_models={},
    )


def test_enabled_targets_and_features(repository):
    assert repository.fetch_enabled_targets() == [
        "s2.host",
        "s3.host",
        "s3.lab-api",
    ]

    rows = repository.fetch_windows(NOW)

    assert len(rows) == 2

    assert {row["target_id"] for row in rows} == {
        "s3.host",
        "s3.lab-api",
    }

    for row in rows:
        window = validate_feature_window(row)

        assert window.quality == "valid"
        assert window.window_end == NOW
        assert window.window_end.tzinfo is UTC


def test_forecast_history_boundaries(repository):
    rows = repository.fetch_history(
        "s3.host",
        NOW,
        previous_samples=5,
    )

    assert len(rows) == 5

    assert [row["window_end"] for row in rows] == [
        NOW - timedelta(minutes=offset) for offset in range(5, 0, -1)
    ]

    assert all(row["target_id"] == "s3.host" for row in rows)

    for row in rows:
        validate_feature_window(row)


def test_engine_to_postgresql_and_replay(repository, engine):
    results = []

    for row in repository.fetch_windows(NOW):
        history = repository.fetch_history(
            row["target_id"],
            NOW,
            previous_samples=5,
        )

        results.extend(engine.infer(row, history))

    assert len(results) == 5

    assert repository.upsert_results(results) == 5

    assert repository.upsert_results(results) == 0

    with repository.connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT COUNT(*)
            FROM public.analysis_results
            WHERE window_end = %s
            """,
            (NOW,),
        )

        assert cursor.fetchone()[0] == 5


def test_quality_upgrade_and_id_preservation(
    repository,
    engine,
):
    row = next(
        item for item in repository.fetch_windows(NOW) if item["target_id"] == "s3.host"
    )

    valid = engine.infer(row)[0]

    missing = {
        **valid,
        "quality": "missing",
        "score": None,
        "is_anomaly": None,
    }

    partial = {
        **missing,
        "quality": "partial",
    }

    original_id = missing["result_id"]

    assert repository.upsert_results([missing]) == 1
    assert repository.upsert_results([partial]) == 1

    valid["result_id"] = str(uuid4())

    assert repository.upsert_results([valid]) == 1

    assert repository.upsert_results([partial]) == 0
    assert repository.upsert_results([missing]) == 0
    assert repository.upsert_results([valid]) == 0

    corrected = {
        **valid,
        "score": valid["score"] + 1.0,
    }

    corrected["is_anomaly"] = corrected["score"] >= corrected["threshold"]

    assert repository.upsert_results([corrected]) == 1

    with repository.connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT result_id::text, quality, score
            FROM public.analysis_results
            WHERE target_id = %s
              AND window_end = %s
              AND method = %s
              AND metric = %s
            """,
            (
                valid["target_id"],
                NOW,
                valid["method"],
                valid["metric"],
            ),
        )

        assert cursor.fetchall() == [
            (
                original_id,
                "valid",
                corrected["score"],
            )
        ]


def test_invalid_decision_rejected(repository, engine):
    row = repository.fetch_windows(NOW)[0]

    result = engine.infer(row)[0]

    result["is_anomaly"] = not result["is_anomaly"]

    with pytest.raises(psycopg.errors.CheckViolation):
        repository.upsert_results([result])


def test_ml_role_cannot_modify_features(repository):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        repository.connection.execute("""
            UPDATE public.features
            SET quality = 'missing'
            WHERE FALSE
        """)


def test_complete_worker_cycle(repository, engine):
    first = run_window(repository, engine, NOW)

    assert first.targets == 3
    assert first.missing_windows == 1
    assert first.generated_results == 9
    assert first.unknown_results == 4
    assert first.written_results == 9

    second = run_window(repository, engine, NOW)

    assert second.written_results == 0

    with repository.connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT COUNT(*)
            FROM public.analysis_results
            WHERE window_end = %s
              AND target_id = 's2.host'
              AND quality = 'missing'
              AND is_anomaly IS NULL
              AND breach_predicted IS NULL
            """,
            (NOW,),
        )

        assert cursor.fetchone()[0] == 4
