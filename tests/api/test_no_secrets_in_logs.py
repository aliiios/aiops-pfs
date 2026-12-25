"""Journaux sans secrets (issue #28) : mot de passe PostgreSQL et jetons jamais ecrits."""

import io
import logging
import sys

import psycopg
import pytest
from fastapi.testclient import TestClient

from aiops_api import log_redaction
from aiops_api.main import app

PASSWORD = "Pw@S3cret-ZZ"                       # '@' NON encode : psycopg en affiche un morceau
LEAKY_URL = f"postgresql://aiops_api_svc:{PASSWORD}@127.0.0.1:1/aiops"
READ = "r" * 32
WEBHOOK = "w" * 32
SECRET_PARTS = ("S3cret-ZZ", PASSWORD, READ, WEBHOOK)


@pytest.fixture
def leaky_env(monkeypatch):
    monkeypatch.delenv("AIOPS_DATABASE_URL_FILE", raising=False)
    monkeypatch.setenv("AIOPS_DATABASE_URL", LEAKY_URL)
    monkeypatch.setenv("AIOPS_WEBHOOK_TOKEN", WEBHOOK)


def log_failed_connection(stream: io.StringIO, with_filter: bool) -> str:
    handler = logging.StreamHandler(stream)
    if with_filter:
        handler.addFilter(log_redaction.SecretRedactingFilter())
    logger = logging.getLogger("aiops.test.redaction")
    logger.addHandler(handler)
    try:
        try:
            psycopg.connect(LEAKY_URL, connect_timeout=2)
        except psycopg.Error:
            logger.exception("worker iteration failed (url=%s)", LEAKY_URL)
    finally:
        logger.removeHandler(handler)
    return stream.getvalue()


def test_the_leak_exists_without_the_filter(leaky_env):
    """Preuve que le test discrimine : sans filtre, un morceau du mot de passe sort."""
    out = log_failed_connection(io.StringIO(), with_filter=False)
    assert "S3cret-ZZ" in out


def test_filter_masks_password_and_its_fragments_in_message_and_traceback(leaky_env):
    out = log_failed_connection(io.StringIO(), with_filter=True)
    assert "worker iteration failed" in out and "Traceback" in out and "***" in out
    for part in SECRET_PARTS:
        assert part not in out, part


def test_tokens_are_masked(leaky_env):
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(log_redaction.SecretRedactingFilter())
    logger = logging.getLogger("aiops.test.tokens")
    logger.addHandler(handler)
    logger.warning("Authorization: Bearer %s / webhook %s", READ, WEBHOOK)
    logger.removeHandler(handler)
    assert READ not in stream.getvalue() and WEBHOOK not in stream.getvalue()


def test_password_from_url_file_is_also_masked(monkeypatch, tmp_path):
    f = tmp_path / "db"
    f.write_text("postgresql://aiops_api_svc:Fil3-S3cret-Pw@postgres:5432/aiops")
    monkeypatch.delenv("AIOPS_DATABASE_URL", raising=False)
    monkeypatch.setenv("AIOPS_DATABASE_URL_FILE", str(f))
    assert "Fil3-S3cret-Pw" in log_redaction.collect_secrets()


def test_worker_main_logs_failure_without_secrets(leaky_env, monkeypatch, caplog):
    """Chemin reel du worker : __main__ --once, base injoignable -> trace d'erreur filtree."""
    from aiops_api.worker import __main__ as worker_main
    monkeypatch.setattr(sys, "argv", ["worker", "--once"])
    monkeypatch.delenv("PROMETHEUS_URL", raising=False)
    caplog.set_level(logging.INFO)
    with pytest.raises(psycopg.Error):
        worker_main.main()
    text = caplog.text + "".join(r.exc_text or "" for r in caplog.records)
    assert "worker iteration failed" in text
    for part in SECRET_PARTS:
        assert part not in text, part


def test_api_answers_503_without_secrets(leaky_env, caplog):
    caplog.set_level(logging.DEBUG)
    with TestClient(app) as client:                      # lifespan : filtre pose
        responses = [
            client.get("/ready"),
            client.get("/api/v1/results", headers={"Authorization": "Bearer " + READ}),
            client.post("/internal/v1/notifications", headers={"Authorization": "Bearer " + WEBHOOK},
                        json={"version": "4", "groupKey": "g", "status": "firing", "receiver": "r",
                              "alerts": [{"status": "firing", "labels": {"alertname": "X"},
                                          "startsAt": "2026-12-25T10:00:00Z", "fingerprint": "f"}]}),
            client.get("/metrics"),
        ]
    assert [r.status_code for r in responses[:3]] == [503, 503, 503]
    blob = caplog.text + "".join(r.text for r in responses)
    for part in SECRET_PARTS:
        assert part not in blob, part


def test_uvicorn_access_log_keeps_working_and_hides_tokens(leaky_env):
    """Le journal d'acces d'uvicorn lit record.args comme un tuple de 5 valeurs : le filtre
    doit garder cette forme (bug trouve au test de charge : "Logging error" a chaque requete)."""
    from uvicorn.logging import AccessFormatter
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(AccessFormatter('%(client_addr)s - "%(request_line)s" %(status_code)s',
                                         use_colors=False))
    handler.addFilter(log_redaction.SecretRedactingFilter())
    logger = logging.getLogger("aiops.test.access")
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    logger.propagate = False
    errors_before = io.StringIO()
    old_stderr, sys.stderr = sys.stderr, errors_before
    try:
        logger.info('%s - "%s %s HTTP/%s" %d', "10.0.0.5:4242", "GET",
                    f"/api/v1/results?token={READ}", "1.1", 200)
    finally:
        sys.stderr = old_stderr
        logger.removeHandler(handler)
    out = stream.getvalue()
    assert "Logging error" not in errors_before.getvalue()
    assert '10.0.0.5:4242 - "GET /api/v1/results?token=*** HTTP/1.1" 200' in out
    assert READ not in out


def test_non_string_args_keep_their_type(leaky_env):
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "%d %s %.1f", (3, WEBHOOK, 2.5), None)
    log_redaction.SecretRedactingFilter().filter(record)
    assert record.getMessage() == "3 *** 2.5"
