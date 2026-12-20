"""Tests de la route /health."""

from fastapi.testclient import TestClient

from aiops_api.main import app

client = TestClient(app)


def test_health_returns_200_and_ok():
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}