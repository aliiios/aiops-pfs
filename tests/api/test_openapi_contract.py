"""Le contrat publie (contracts/openapi.json) doit decrire exactement l'API reelle.

Regenerer apres un changement voulu de l'API :
  cd api && uv run python ../tests/api/test_openapi_contract.py
"""

import json
from pathlib import Path

from aiops_api.main import app

CONTRACT = Path(__file__).resolve().parents[2] / "contracts" / "openapi.json"
READ_ROUTES = ("/api/v1/results", "/api/v1/incidents", "/api/v1/live", "/api/v1/history", "/api/v1/episodes")


def test_contract_matches_the_running_application():
    assert json.loads(CONTRACT.read_text(encoding="utf-8")) == app.openapi(), (
        "contracts/openapi.json est perime : le regenerer (voir l'en-tete de ce test)"
    )


def test_read_routes_document_their_token_and_refusals():
    doc = app.openapi()
    assert doc["components"]["securitySchemes"]["readToken"] == {
        "type": "http",
        "scheme": "bearer",
        "description": "Jeton du role 'read' : en-tete Authorization: Bearer <jeton>",
    }
    for path in READ_ROUTES:
        op = doc["paths"][path]["get"]
        assert op["security"] == [{"readToken": []}], path
        assert {"401", "403", "503"} <= set(op["responses"]), path
        assert "authorization" not in [p["name"].lower() for p in op.get("parameters", [])], path


def test_topology_needs_the_token_but_never_answers_503():
    """La topologie signale une source en panne dans sa section : elle repond toujours 200."""
    op = app.openapi()["paths"]["/api/v1/topology"]["get"]
    assert op["security"] == [{"readToken": []}]
    assert {"401", "403"} <= set(op["responses"]) and "503" not in op["responses"]


def test_probes_stay_open_and_internal_webhook_stays_hidden():
    doc = app.openapi()
    for path in ("/health", "/ready"):
        assert "security" not in doc["paths"][path]["get"], path
    assert not any(p.startswith("/internal/") for p in doc["paths"])
    assert "webhookToken" not in doc["components"]["securitySchemes"]


if __name__ == "__main__":
    CONTRACT.write_text(json.dumps(app.openapi(), indent=2), encoding="utf-8")
    print(f"contrat regenere : {CONTRACT}")
