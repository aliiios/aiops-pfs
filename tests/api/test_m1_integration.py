"""Retour arriere de l'integration M4 <-> Prometheus de M1 (review M1 sur #55).

Le script deploy/m4/m1-integration.sh tourne sur node0 (Linux) : ces tests le jouent sur une
copie simulee de node0, avec de faux `docker` et `curl` (aucun Docker reel necessaire).
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "deploy" / "m4" / "m1-integration.sh"
pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or not all(shutil.which(t) for t in ("bash", "flock", "sha256sum")),
    reason="script Linux (node0) : bash + flock + sha256sum requis",
)

FAKE_DOCKER = r"""#!/usr/bin/env bash
echo "$*" >> "$SIM/docker.log"
case "$1" in
  inspect)
    fmt="${*: -1}"
    case "$fmt" in
      *working_dir*) echo "$SIM/srv/aiops/project/infra" ;;
      *config_files*) echo "$SIM/srv/aiops/project/infra/compose.s1.yml" ;;
      *'compose.project"'*) echo aiops-s1 ;;
      *Config.Image*) echo prom/prometheus:v3.17.0 ;;
    esac ;;
  ps) cat "$SIM/m4_running" 2>/dev/null || true ;;
  run) exit "${FAKE_PROMTOOL_RC:-0}" ;;
  compose)
    if grep -q aiops-alerts "$SIM/srv/aiops/project/monitoring/prometheus/prometheus.yml"; then
      touch "$SIM/rules_loaded"; else rm -f "$SIM/rules_loaded"; fi ;;
esac
"""

FAKE_CURL = r"""#!/usr/bin/env bash
url="${*: -1}"
case "$url" in
  */-/ready) [ -e "$SIM/not_ready" ] && exit 7; echo ready ;;
  */api/v1/rules)
    if [ -e "$SIM/rules_loaded" ]; then echo '{"groups":[{"rules":[{"name":"AIOpsIncidentActive"}]}]}';
    else echo '{"groups":[]}'; fi ;;
esac
"""

PROM_BEFORE = "rule_files:\n  - /etc/prometheus/rules/*.yml\nscrape_configs: []  # M1\n"
COMPOSE_BEFORE = "name: aiops-s1\nservices:\n  prometheus: {}  # M1\n"


@pytest.fixture
def node0(tmp_path):
    sim = tmp_path
    m1 = sim / "srv/aiops/project"
    (m1 / "monitoring/prometheus").mkdir(parents=True)
    (m1 / "infra").mkdir()
    (m1 / "monitoring/prometheus/prometheus.yml").write_text(PROM_BEFORE)
    (m1 / "infra/compose.s1.yml").write_text(COMPOSE_BEFORE)
    kit = sim / "srv/aiops/m4/project"
    shutil.copytree(REPO / "alerts", kit / "alerts")
    bin_dir = sim / "bin"
    bin_dir.mkdir()
    for name, body in (("docker", FAKE_DOCKER), ("curl", FAKE_CURL)):
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    env = {**os.environ, "SIM": str(sim), "AIOPS_ROOT": str(sim / "srv/aiops"),
           "DOCKER": str(bin_dir / "docker"), "CURL": str(bin_dir / "curl"),
           "READY_TRIES": "2", "READY_SLEEP": "0"}

    def run(*args, **extra):
        return subprocess.run(["bash", str(SCRIPT), *args], env={**env, **extra},
                              capture_output=True, text=True)

    def edit_m1():  # ce que fait l'humain en section 3 du README
        p = m1 / "monitoring/prometheus/prometheus.yml"
        p.write_text(p.read_text() + "  # M4\n  - /etc/aiops-alerts/rules/*.yml\n")
        c = m1 / "infra/compose.s1.yml"
        c.write_text(c.read_text() + "      - ../alerts:/etc/aiops-alerts:ro\n")

    return sim, m1, run, edit_m1


def deploy(run, edit_m1):
    assert run("install").returncode == 0
    edit_m1()
    r = run("apply")
    assert r.returncode == 0, r.stderr


def test_full_cycle_restores_m1_byte_for_byte_and_removes_only_m4_files(node0):
    sim, m1, run, edit_m1 = node0
    deploy(run, edit_m1)
    assert (sim / "rules_loaded").exists()
    r = run("rollback")
    assert r.returncode == 0, r.stderr
    assert (m1 / "monitoring/prometheus/prometheus.yml").read_text() == PROM_BEFORE
    assert (m1 / "infra/compose.s1.yml").read_text() == COMPOSE_BEFORE
    assert not (m1 / "alerts").exists()
    assert not (sim / "rules_loaded").exists()
    assert "-p aiops-s1" in (sim / "docker.log").read_text()      # jamais un 2e Prometheus
    assert list((sim / "srv/aiops/backup").glob("m4-integration.rolled-back-*"))
    assert "rien a faire" in run("rollback").stdout                # 2e lancement : sans effet


def test_preexisting_alerts_folder_is_never_touched(node0):
    sim, m1, run, _ = node0
    (m1 / "alerts").mkdir()
    (m1 / "alerts/m1-own.yml").write_text("groups: []\n")
    r = run("install")
    assert r.returncode != 0 and "existe deja" in r.stderr
    assert not (sim / "srv/aiops/backup/m4-integration").exists()
    assert run("rollback").returncode == 0
    assert (m1 / "alerts/m1-own.yml").read_text() == "groups: []\n"


def test_file_added_by_someone_else_in_alerts_is_kept(node0):
    _, m1, run, edit_m1 = node0
    deploy(run, edit_m1)
    (m1 / "alerts/m1-later.yml").write_text("groups: []\n")
    assert run("rollback").returncode == 0
    assert [p.name for p in (m1 / "alerts").rglob("*") if p.is_file()] == ["m1-later.yml"]


def test_modified_m4_rule_stops_before_any_change(node0):
    sim, m1, run, edit_m1 = node0
    deploy(run, edit_m1)
    rule = next((m1 / "alerts/rules").glob("*.yml"))
    rule.write_text(rule.read_text() + "# change\n")
    prom = (m1 / "monitoring/prometheus/prometheus.yml").read_text()
    r = run("rollback")
    assert r.returncode != 0 and "modifie" in r.stderr
    assert (m1 / "monitoring/prometheus/prometheus.yml").read_text() == prom   # rien restaure
    assert rule.exists() and (sim / "srv/aiops/backup/m4-integration").exists()


def test_m1_change_after_deployment_is_never_overwritten(node0):
    _, m1, run, edit_m1 = node0
    deploy(run, edit_m1)
    p = m1 / "monitoring/prometheus/prometheus.yml"
    p.write_text(p.read_text() + "  # nouveau job ajoute par M1\n")
    r = run("rollback")
    assert r.returncode != 0 and "APRES le deploiement" in r.stderr
    assert "nouveau job ajoute par M1" in p.read_text()


def test_altered_backup_stops_before_restoring(node0):
    sim, m1, run, edit_m1 = node0
    deploy(run, edit_m1)
    (sim / "srv/aiops/backup/m4-integration/prometheus.yml.before").write_text("corrompu\n")
    current = (m1 / "monitoring/prometheus/prometheus.yml").read_text()
    r = run("rollback")
    assert r.returncode != 0 and "sauvegarde alteree" in r.stderr
    assert (m1 / "monitoring/prometheus/prometheus.yml").read_text() == current


def test_running_m4_services_block_rollback(node0):
    sim, _, run, edit_m1 = node0
    deploy(run, edit_m1)
    (sim / "m4_running").write_text("abc123\n")
    r = run("rollback")
    assert r.returncode != 0 and "services M4 tournent encore" in r.stderr


def test_unhealthy_prometheus_keeps_m4_files_and_state(node0):
    sim, m1, run, edit_m1 = node0
    deploy(run, edit_m1)
    (sim / "not_ready").touch()
    r = run("rollback")
    assert r.returncode != 0 and "ne repond pas" in r.stderr
    assert (m1 / "alerts").exists() and (sim / "srv/aiops/backup/m4-integration").exists()


def test_invalid_config_is_refused_by_promtool(node0):
    _, _, run, edit_m1 = node0
    assert run("install").returncode == 0
    edit_m1()
    r = run("apply", FAKE_PROMTOOL_RC="1")
    assert r.returncode != 0 and "promtool" in r.stderr


def test_apply_refuses_when_m1_files_were_not_edited(node0):
    _, _, run, _ = node0
    assert run("install").returncode == 0
    r = run("apply")
    assert r.returncode != 0 and "n'ont pas ete modifies" in r.stderr


def test_only_one_run_at_a_time(node0):
    sim, _, run, _ = node0
    lock = sim / "srv/aiops/backup/.m4-integration.lock"
    lock.parent.mkdir(parents=True)
    holder = subprocess.Popen(["flock", str(lock), "sleep", "5"])
    try:
        import time
        time.sleep(0.3)
        r = run("install")
        assert r.returncode != 0 and "en cours" in r.stderr
    finally:
        holder.kill()


def test_copied_rules_are_readable_by_prometheus_but_backups_are_private(node0):
    """Prometheus tourne en 'nobody' : il doit lire les regles ; la sauvegarde reste privee."""
    sim, m1, run, _ = node0
    assert run("install").returncode == 0
    for path in (m1 / "alerts").rglob("*"):
        assert path.stat().st_mode & 0o004, path                 # lisible par tous
        if path.is_dir():
            assert path.stat().st_mode & 0o001, path             # traversable
    state = sim / "srv/aiops/backup/m4-integration"
    assert state.stat().st_mode & 0o077 == 0                     # sauvegarde : rssp seulement
