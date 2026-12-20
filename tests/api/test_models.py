"""Tests des modeles Pydantic de l'API."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from aiops_api.models.incident import Incident
from aiops_api.models.page import Page
from aiops_api.models.result import AnalysisResult

ML_FIXTURES = Path(__file__).resolve().parents[2] / "contracts" / "fixtures" / "ml"

VALID_RESULT = {
    "result_id": "00000000-0000-4000-8000-000000000001",
    "target_id": "s3.lab-api",
    "window_end": "2026-12-18T10:00:00Z",
    "future_ts": "2026-12-18T10:00:00Z",
    "kind": "anomaly",
    "metric": "cpu_pct",
    "method": "static",
    "score": 15.0,
    "threshold": 0.0,
    "value": None,
    "unit": "pct",
    "horizon_s": 0,
    "eta_s": None,
    "model_version": "baseline-dev-v1",
    "quality": "valid",
    "is_anomaly": True,
    "breach_predicted": None,
}

VALID_INCIDENT = {
    "incident_id": "00000000-0000-4000-8000-0000000000a1",
    "target_id": "s3.lab-api",
    "type": "cpu_anomaly",
    "severity": "warning",
    "status": "open",
    "reason": "anomaly_detected",
    "opened_at": "2026-12-18T10:01:00Z",
    "updated_at": "2026-12-18T10:01:00Z",
}


def test_valid_result_is_accepted():
    result = AnalysisResult.model_validate(VALID_RESULT)
    assert result.is_anomaly is True


def test_unknown_quality_is_rejected():
    bad = {**VALID_RESULT, "quality": "good"}
    with pytest.raises(ValidationError):
        AnalysisResult.model_validate(bad)


def test_timestamp_without_timezone_is_rejected():
    bad = {**VALID_RESULT, "window_end": "2026-12-18T10:00:00"}
    with pytest.raises(ValidationError):
        AnalysisResult.model_validate(bad)


def test_valid_incident_is_accepted():
    incident = Incident.model_validate(VALID_INCIDENT)
    assert incident.status == "open"
    assert incident.resolved_at is None


def test_unknown_incident_status_is_rejected():
    bad = {**VALID_INCIDENT, "status": "closed"}
    with pytest.raises(ValidationError):
        Incident.model_validate(bad)


def test_page_wraps_items_with_schema_version():
    page = Page[Incident](items=[Incident.model_validate(VALID_INCIDENT)])
    data = page.model_dump(mode="json")
    assert data["schema_version"] == 1
    assert data["next_cursor"] is None
    assert len(data["items"]) == 1


def test_ml_contract_fixtures_match_api_model():
    """Test de contrat : chaque fixture de M3 doit etre lisible par l'API."""
    files = sorted(ML_FIXTURES.glob("*.json"))
    if not files:
        pytest.skip("Fixtures ML absentes (PR #34 pas encore dans cette branche)")
    for file in files:
        AnalysisResult.model_validate(json.loads(file.read_text(encoding="utf-8")))
