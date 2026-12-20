"""Kit de deploiement M4 (deploy/m4, api/Dockerfile) : verifications automatiques.

Pas de Docker en CI : on verifie la coherence et la securite des fichiers, et le
chargement de l'URL de base depuis un fichier secret.
"""

import re
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
DEPLOY = REPO / "deploy" / "m4"


@pytest.fixture(scope="module")
def compose() -> dict:
    return yaml.safe_load((DEPLOY / "compose.yml").read_text(encoding="utf-8"))


def test_expected_services(compose):
    assert set(compose["services"]) == {"aiops-api", "incident-worker", "alertmanager", "grafana"}


def test_ports_are_published_on_localhost_only(compose):
    for name, svc in compose["services"].items():
        for port in svc.get("ports", []):
            assert str(port).startswith("127.0.0.1:"), f"{name}: {port}"


def test_images_are_pinned(compose):
    for name, svc in compose["services"].items():
        image = svc["image"]
        assert ":" in image and not image.endswith(":latest"), f"{name}: {image}"


def test_hardening_everywhere(compose):
    for name, svc in compose["services"].items():
        assert "no-new-privileges:true" in svc.get("security_opt", []), name
        assert svc.get("cap_drop") == ["ALL"], name
        assert svc.get("restart") == "unless-stopped", name
        assert "mem_limit" in svc and "cpus" in svc, name


def test_no_secret_value_in_compose(compose):
    text = (DEPLOY / "compose.yml").read_text(encoding="utf-8")
    for line in text.splitlines():
        if re.search(r"(PASSWORD|TOKEN|SECRET)[A-Z_]*:\s*\S", line) and "__FILE" not in line:
            value = line.split(":", 1)[1].strip()
            assert value.startswith("${") or value.startswith("/run/secrets/"), line
    for secret in compose["secrets"].values():
        assert secret["file"].startswith("${AIOPS_SECRETS_DIR")


def test_bind_mounts_point_to_existing_repo_files(compose):
    for name, svc in compose["services"].items():
        for volume in svc.get("volumes", []):
            source = volume.split(":")[0]
            if source.startswith("."):
                assert (DEPLOY / source).resolve().exists(), f"{name}: {source}"


def test_networks_m1_and_database(compose):
    assert compose["networks"]["s1"] == {"name": "aiops-s1_default", "external": True}
    assert compose["networks"]["data"] == {"name": "aiops-m2-s1_data_network", "external": True}
    services = compose["services"]
    for name in ("aiops-api", "incident-worker", "grafana"):
        assert set(services[name]["networks"]) == {"s1", "data"}, name
    assert services["alertmanager"]["networks"] == ["s1"]   # pas d'acces a la base


def test_alertmanager_reaches_api_by_service_name_with_the_mounted_token(compose):
    cfg = yaml.safe_load((REPO / "alerts" / "alertmanager.yml").read_text(encoding="utf-8"))
    hook = cfg["receivers"][0]["webhook_configs"][0]
    assert hook["url"] == "http://aiops-api:8000/internal/v1/notifications"
    am_secret = compose["services"]["alertmanager"]["secrets"][0]
    assert am_secret["target"] == hook["http_config"]["authorization"]["credentials_file"]
    api_env = compose["services"]["aiops-api"]["environment"]
    assert api_env["AIOPS_WEBHOOK_TOKEN_FILE"] == "/run/secrets/aiops_webhook_token"


def test_worker_uses_same_image_with_prometheus_probe(compose):
    worker, api = compose["services"]["incident-worker"], compose["services"]["aiops-api"]
    assert worker["image"] == api["image"]
    assert worker["command"] == ["python", "-m", "aiops_api.worker"]
    assert worker["environment"]["PROMETHEUS_URL"] == "http://prometheus:9090"
    assert worker["deploy"]["replicas"] == 1
    assert "ports" not in worker


def test_dockerfile_is_reproducible_and_non_root():
    text = (REPO / "api" / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"uv==\d+\.\d+\.\d+", text)
    assert "uv sync --locked --no-dev" in text
    assert re.search(r"^USER 10001$", text, flags=re.MULTILINE)
    assert "FROM python:3.12-slim" in text
    ignore = (REPO / "api" / "Dockerfile.dockerignore").read_text(encoding="utf-8")
    assert "**/.env" in ignore and "**/.venv" in ignore
    assert not (REPO / ".dockerignore").exists()  # ne pas impacter les autres images (ml/, lab/)


def test_env_template_has_no_real_secret_and_env_is_ignored():
    example = (DEPLOY / "env.example").read_text(encoding="utf-8")
    assert "AIOPS_PG_GRAFANA_PASSWORD=change-me" in example
    assert ".env" in (DEPLOY / ".gitignore").read_text(encoding="utf-8").split()


# --- URL de la base depuis un fichier secret ---------------------------------------

def test_database_url_from_file(monkeypatch, tmp_path):
    from aiops_api.deps import get_database_url

    f = tmp_path / "url"
    f.write_text("postgresql://u:p@db:5432/aiops\n", encoding="utf-8")
    monkeypatch.setenv("AIOPS_DATABASE_URL", "postgresql://other")
    monkeypatch.setenv("AIOPS_DATABASE_URL_FILE", str(f))
    assert get_database_url() == "postgresql://u:p@db:5432/aiops"   # le fichier l'emporte


@pytest.mark.parametrize("content", [None, "", "   \n"])
def test_unreadable_or_empty_database_url_file_fails_loudly(monkeypatch, tmp_path, content):
    """Jamais de retour silencieux aux fixtures d'exemple en production."""
    from aiops_api.deps import get_database_url

    f = tmp_path / "url"
    if content is not None:
        f.write_text(content, encoding="utf-8")
    monkeypatch.setenv("AIOPS_DATABASE_URL_FILE", str(f))
    with pytest.raises(RuntimeError):
        get_database_url()
