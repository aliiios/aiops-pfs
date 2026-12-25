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


def _secret_names(service: dict) -> set[str]:
    return {s if isinstance(s, str) else s["source"] for s in service.get("secrets", [])}


def test_read_token_goes_to_the_api_only(compose):
    """Issue #28 : jeton de lecture distinct, monte seulement dans l'API (moindre exposition)."""
    api = compose["services"]["aiops-api"]
    assert api["environment"]["AIOPS_READ_TOKEN_FILE"] == "/run/secrets/aiops_read_token"
    assert "aiops_read_token" in _secret_names(api)
    for name, service in compose["services"].items():
        if name != "aiops-api":
            assert "aiops_read_token" not in _secret_names(service), name
    assert compose["secrets"]["aiops_read_token"]["file"].endswith("/aiops_read_token")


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


# --- review M1 sur #55 : validation Docker reelle en CI + retour arriere complet ------

WORKFLOW = REPO / ".github" / "workflows" / "m4-deploy.yml"


def test_ci_workflow_really_runs_docker():
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert wf["permissions"] == {"contents": "read"}
    steps = wf["jobs"]["deploy-kit"]["steps"]
    checkout = steps[0]
    assert re.fullmatch(r"actions/checkout@[0-9a-f]{40}", checkout["uses"])   # action epinglee
    assert checkout["with"]["persist-credentials"] is False
    runs = "\n".join(step.get("run", "") for step in steps)
    for needed in ("config --quiet", "pull alertmanager grafana", "build aiops-api",
                   "up -d aiops-api alertmanager grafana", "amtool", "down -v"):
        assert needed in runs, needed
    assert steps[-1]["if"] == "always()"                                       # nettoyage garanti


def test_runbook_rollback_restores_m1_prometheus_config():
    """Review M1 sur #55 : le retour arriere passe par le script verifie (tests dans
    test_m1_integration.py), jamais par des commandes manuelles qui continuent apres une erreur."""
    text = (DEPLOY / "README.md").read_text(encoding="utf-8")
    rollback = text[text.index("## 7. Retour arrière"):]
    for needed in ("compose.yml down", "m1-integration.sh rollback", "sha256sum -c",
                   "-/ready", "count(up == 1)", 'up{job="aiops-api"}', "alertmanagers",
                   "alerts-created-by-m4.sha256", "rien n'est écrasé"):
        assert needed in rollback, needed
    section3 = text[text.index("## 3."):text.index("## 4.")]
    for needed in ("m1-integration.sh install", "m1-integration.sh apply", "up-before.json"):
        assert needed in section3, needed
    # plus aucune suppression ni copie manuelle du dossier alerts/
    assert "rm -rf" not in text and "cp -r " not in text


def test_runbook_uses_real_node0_paths():
    # Verifie sur node0 (docker inspect) : M1 = /srv/aiops/project (copie, PAS un depot Git).
    text = (DEPLOY / "README.md").read_text(encoding="utf-8")
    assert "~/aiops-pfs" not in text
    for git_only in ("git diff", "git rev-parse HEAD", "git pull"):
        assert git_only not in text, git_only
    assert "/srv/aiops/m4/project/deploy/m4" in text
    # l'image promtool = celle qui tourne chez M1, jamais une version ecrite a la main
    assert "prom/prometheus:v" not in text
    script = (DEPLOY / "m1-integration.sh").read_text(encoding="utf-8")
    assert 'M1_DIR="${M1_DIR:-$AIOPS_ROOT/project}"' in script
    assert 'AIOPS_ROOT="${AIOPS_ROOT:-/srv/aiops}"' in script
    assert script.startswith("#!/usr/bin/env bash\n") and "set -euo pipefail" in script
    # Git sous Windows ignore le bit executable : le guide lance toujours le script via bash.
    for line in text.splitlines():
        if "m1-integration.sh " in line and line.lstrip().startswith("/"):
            raise AssertionError(f"lancer via 'bash ...' : {line}")


def test_ci_workflow_job_env_uses_only_allowed_contexts():
    # "runner" (ou "env"/"steps") au niveau job rend le workflow INVALIDE : GitHub ne le lance pas.
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    job_env = " ".join(str(v) for v in wf["jobs"]["deploy-kit"].get("env", {}).values())
    for expression in re.findall(r"\$\{\{(.*?)\}\}", job_env):
        for forbidden in ("runner.", "env.", "steps.", "job."):
            assert forbidden not in expression, expression


def test_ci_workflow_checks_cannot_silently_pass():
    # Sous "set -e", une ligne "! commande" ne fait JAMAIS echouer l'etape (SC2251).
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    for step in wf["jobs"]["deploy-kit"]["steps"]:
        for line in step.get("run", "").splitlines():
            assert not line.strip().startswith("! "), (step["name"], line)
