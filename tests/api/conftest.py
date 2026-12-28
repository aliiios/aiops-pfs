"""Configuration commune des tests API.

Les routes /api/v1/* exigent le jeton du role "read" (issue #28) : il est configure pour
chaque test. Les tests qui creent un client de lecture l'utilisent avec READ_HEADERS.
"""

import pytest

READ_TOKEN = "r" * 32
READ_HEADERS = {"Authorization": "Bearer " + READ_TOKEN}


@pytest.fixture(autouse=True)
def _read_token(monkeypatch):
    monkeypatch.delenv("AIOPS_READ_TOKEN_FILE", raising=False)
    monkeypatch.setenv("AIOPS_READ_TOKEN", READ_TOKEN)
