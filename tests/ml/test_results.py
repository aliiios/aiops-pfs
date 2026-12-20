import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from ml.src.input_validation import FeatureWindow
from ml.src.results import (
    build_anomaly_result,
    build_forecast_result,
)

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "contracts/result.schema.json"

SCHEMA = json.loads(SCHEMA_PATH.read_text())

VALIDATOR = Draft202012Validator(
    SCHEMA,
    format_checker=Draft202012Validator.FORMAT_CHECKER,
)


def make_window(quality="valid"):
    return FeatureWindow(
        target_id="s3.host",
        profile="host",
        window_end=datetime(2026, 12, 19, 18, 0, tzinfo=UTC),
        ingested_at=datetime(2026, 12, 19, 18, 0, 20, tzinfo=UTC),
        quality=quality,
        schema_version=1,
        metrics={},
        counts={},
    )


def anomaly(window=None, **changes):
    parameters = {
        "metric": "cpu_pct",
        "method": "static",
        "unit": "pct",
        "model_version": "static-test-v1",
        "score": 15.0,
        "threshold": 0.0,
    }

    parameters.update(changes)

    return build_anomaly_result(
        window or make_window(),
        **parameters,
    )


def forecast(window=None, **changes):
    parameters = {
        "method": "linear",
        "model_version": "linear-test-v1",
        "value": 82.0,
        "threshold": 80.0,
        "eta_s": 240.0,
    }

    parameters.update(changes)

    return build_forecast_result(
        window or make_window(),
        **parameters,
    )


def verify_schema(result):
    VALIDATOR.validate(result)
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize(
    ("score", "expected"),
    [
        (-1.0, False),
        (0.0, True),
        (15.0, True),
    ],
)
def test_anomaly_decisions(score, expected):
    result = anomaly(score=score)

    assert result["is_anomaly"] is expected
    assert result["breach_predicted"] is None
    assert result["horizon_s"] == 0
    assert result["future_ts"] == result["window_end"]

    verify_schema(result)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (79.0, False),
        (80.0, True),
        (82.0, True),
    ],
)
def test_forecast_decisions(value, expected):
    result = forecast(value=value)

    assert result["breach_predicted"] is expected
    assert result["is_anomaly"] is None
    assert result["score"] is None
    assert result["horizon_s"] == 300
    assert result["future_ts"] == "2026-12-19T18:05:00Z"

    verify_schema(result)


@pytest.mark.parametrize("quality", ["partial", "missing"])
def test_unknown_anomaly(quality):
    result = anomaly(
        make_window(quality),
        score=None,
    )

    assert result["score"] is None
    assert result["is_anomaly"] is None

    verify_schema(result)


@pytest.mark.parametrize("quality", ["partial", "missing"])
def test_unknown_forecast(quality):
    result = forecast(
        make_window(quality),
        value=None,
        eta_s=None,
    )

    assert result["value"] is None
    assert result["eta_s"] is None
    assert result["breach_predicted"] is None

    verify_schema(result)


def test_deterministic_result_id():
    assert anomaly()["result_id"] == anomaly()["result_id"]

    assert forecast()["result_id"] == forecast()["result_id"]


def test_model_versions_have_distinct_ids():
    first = anomaly()
    second = anomaly(model_version="static-test-v2")

    assert first["result_id"] != second["result_id"]


def test_anomaly_and_forecast_ids_are_distinct():
    assert anomaly()["result_id"] != forecast()["result_id"]


def test_quality_downgrade():
    result = forecast(
        value=None,
        eta_s=None,
        quality="partial",
    )

    assert result["quality"] == "partial"
    assert result["breach_predicted"] is None

    verify_schema(result)


def test_quality_upgrade_rejected():
    with pytest.raises(ValueError):
        anomaly(make_window("partial"), quality="valid")


def test_unknown_anomaly_with_score_rejected():
    with pytest.raises(ValueError):
        anomaly(make_window("missing"))


def test_unknown_forecast_with_value_rejected():
    with pytest.raises(ValueError):
        forecast(make_window("partial"))


@pytest.mark.parametrize(
    "score",
    [float("nan"), float("inf"), float("-inf")],
)
def test_nonfinite_score_rejected(score):
    with pytest.raises(ValueError):
        anomaly(score=score)


@pytest.mark.parametrize("value", [-1.0, 101.0])
def test_invalid_forecast_value(value):
    with pytest.raises(ValueError):
        forecast(value=value)


def test_negative_eta_rejected():
    with pytest.raises(ValueError):
        forecast(eta_s=-1.0)


def test_application_disk_forecast_rejected():
    window = replace(
        make_window(),
        target_id="s3.lab-api",
        profile="lab_api",
    )

    with pytest.raises(ValueError):
        forecast(window)


def test_zero_eta_preserved():
    result = forecast(eta_s=0.0)

    assert result["eta_s"] == 0.0

    verify_schema(result)


def test_unknown_eta_preserved():
    result = forecast(eta_s=None)

    assert result["eta_s"] is None

    verify_schema(result)
