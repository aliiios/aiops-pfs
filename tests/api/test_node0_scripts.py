"""Scripts d'exploitation de node0 (deploy/m4/node0/) : regles de surete verifiees sur le texte,
et controle des secrets de collect-evidence.sh execute pour de vrai (Linux seulement)."""

import os
import re
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
NODE0 = REPO / "deploy" / "m4" / "node0"
SCRIPTS = sorted(NODE0.glob("*.sh"))
READ_ONLY = ("live-check.sh", "collect-evidence.sh")
POSIX = os.name != "nt" and shutil.which("bash") and shutil.which("curl") and shutil.which("python3")


def text(name: str) -> str:
    return (NODE0 / name).read_text(encoding="utf-8")


def test_expected_scripts_are_present_and_documented():
    names = {p.name for p in SCRIPTS}
    assert names == {"deploy.sh", "scenarios.sh", "live-check.sh", "collect-evidence.sh"}
    guide = (REPO / "deploy" / "m4" / "README.md").read_text(encoding="utf-8")
    section = guide[guide.index("## 8. Scripts node0"):]
    for name in names:
        assert f"`{name}" in section, name


@pytest.mark.parametrize("path", SCRIPTS, ids=lambda p: p.name)
def test_script_header_and_line_endings(path):
    body = path.read_text(encoding="utf-8")
    assert body.startswith("#!/usr/bin/env bash\n")
    assert re.search(r"^set -[eu]+o pipefail|^set -u", body, re.M)
    if os.name != "nt":
        # Sous Windows, Git peut ajouter des \r a la copie locale (core.autocrlf) ; le kit envoye sur
        # node0 est fait avec core.autocrlf=false et deploy.sh refuse un kit en CRLF.
        assert b"\r" not in path.read_bytes()  # un \r casse bash sur node0


@pytest.mark.parametrize("path", SCRIPTS, ids=lambda p: p.name)
def test_tokens_never_on_a_command_line(path):
    body = path.read_text(encoding="utf-8")
    # un jeton dans -H "Authorization: ..." serait visible avec ps : il passe par -K - (entree standard)
    assert not re.search(r"""-H\s+["']Authorization""", body)
    assert "Authorization: Bearer" not in body or "-K -" in body
    # docker sans mot de passe interactif (sudo -n) : jamais de blocage en attente de saisie
    assert not re.search(r"sudo docker", body)


@pytest.mark.parametrize("name", READ_ONLY)
def test_read_only_scripts_change_nothing(name):
    body = text(name)
    forbidden = [
        r"network\s+(dis)?connect",                                  # reseau des conteneurs
        r"compose\b[^\n]*\s(restart|up|down|stop|start|rm)\b",       # services M4
        # exec autorise seulement pour lire : python de l'API (SELECT) ou cat d'un fichier monte
        r"(\$DOCKER|docker)\s+(stop|kill|rm|restart|start|exec\s+(?!-i aiops-m4-aiops-api-1 python|\"\$c\" cat ))",
        r"\b(INSERT|UPDATE|DELETE|TRUNCATE|DROP|ALTER|CREATE)\s",    # SQL en ecriture
    ]
    for pattern in forbidden:
        assert not re.search(pattern, body), pattern
    assert "c.read_only = True" in body  # session PostgreSQL en lecture seule


def test_scenarios_always_reconnect_the_database_network():
    body = text("scenarios.sh")
    assert "trap reconnect EXIT INT TERM" in body


@pytest.mark.skipif(not POSIX, reason="bash, curl et python3 requis (Linux)")
@pytest.mark.parametrize("path", SCRIPTS, ids=lambda p: p.name)
def test_bash_syntax(path):
    subprocess.run(["bash", "-n", str(path)], check=True)


def run_collect(tmp_path: Path, deployed_commit: str):
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    (secrets / "aiops_read_token").write_text("read-token-value-0123456789abcdef")
    (secrets / "aiops_webhook_token").write_text("webhook-token-value-0123456789abcd")
    (secrets / "aiops_api_database_url").write_text("postgresql://aiops_api_svc:Db%40Pass-9876@postgres:5432/aiops")
    root = tmp_path / "root"
    root.mkdir()
    (root / "DEPLOYED_COMMIT").write_text(deployed_commit)
    out = tmp_path / "out"
    out.mkdir()
    closed = "http://127.0.0.1:9"  # port ferme : chaque source est illisible, la collecte continue
    env = {**os.environ, "API_URL": closed, "PROM_URL": closed, "AM_URL": closed, "DOCKER": "", "PYRUN": "",
           "SECRETS": str(secrets), "ROOT": str(root), "OUTDIR": str(out)}
    proc = subprocess.run(["bash", str(NODE0 / "collect-evidence.sh")], env=env, capture_output=True,
                          text=True, timeout=120)
    return proc, out


@pytest.mark.skipif(not POSIX, reason="bash, curl et python3 requis (Linux)")
def test_collect_evidence_builds_a_verifiable_archive(tmp_path):
    proc, out = run_collect(tmp_path, "0be7f5f5ab1671727e44864e370054b7ee2bd853")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    [archive] = list(out.glob("m4-evidence-*.tar.gz"))
    with tarfile.open(archive) as tar:
        names = tar.getnames()
        sums = tar.extractfile(next(n for n in names if n.endswith("/SHA256SUMS"))).read().decode()
    assert any(n.endswith("/meta/meta.txt") for n in names)
    assert any(n.endswith("/live-check.txt") for n in names)
    assert "./meta/meta.txt" in sums


@pytest.mark.skipif(not POSIX, reason="bash, curl et python3 requis (Linux)")
@pytest.mark.parametrize("leaked", ["read-token-value-0123456789abcdef", "Db@Pass-9876", "Db%40Pass-9876"])
def test_collect_evidence_refuses_any_secret(tmp_path, leaked):
    proc, out = run_collect(tmp_path, f"commit {leaked}")
    assert proc.returncode == 1
    assert "SECRET TROUVE dans : meta/meta.txt" in proc.stdout
    assert leaked not in proc.stdout + proc.stderr  # le secret lui-meme n'est jamais affiche
    assert not list(out.iterdir())  # aucune archive ecrite


def test_live_check_expects_the_alertmanager_configured_by_m1():
    """La destination attendue par live-check.sh est exactement celle du bloc alerting de M1."""
    import yaml

    prom = yaml.safe_load((REPO / "monitoring" / "prometheus" / "prometheus.yml").read_text(encoding="utf-8"))
    targets = [t for am in prom["alerting"]["alertmanagers"] for sc in am["static_configs"] for t in sc["targets"]]
    default = re.search(r'AM_TARGET="\$\{AM_TARGET:-([^}]+)\}"', text("live-check.sh")).group(1)
    assert targets == [default]


def fake_prometheus(alertmanager_urls):
    """Faux Prometheus (API HTTP) pour tester la section 3 de live-check.sh sans infrastructure."""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    rules = [{"name": n, "health": "ok"} for n in ("AIOpsIncidentActive", "AIOpsIncidentSourceDown", "AIOpsApiDown")]
    answers = {
        "/-/ready": "Prometheus Server is Ready.",
        "/api/v1/targets": {"status": "success", "data": {"activeTargets": [{"health": "up"}]}},
        "/api/v1/rules": {"status": "success", "data": {"groups": [{"name": "aiops-incidents", "rules": rules}]}},
        "/api/v1/alertmanagers": {"status": "success", "data": {
            "activeAlertmanagers": [{"url": u} for u in alertmanager_urls]}},
    }

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - nom impose par http.server
            body = answers.get(self.path.split("?")[0])
            if body is None:
                self.send_response(404)
                self.end_headers()
                return
            data = body if isinstance(body, str) else json.dumps(body)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(data.encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.mark.skipif(not POSIX, reason="bash, curl et python3 requis (Linux)")
@pytest.mark.parametrize(("urls", "expected"), [
    (["http://alertmanager:9093/api/v2/alerts"], "OK      Prometheus envoie ses alertes a alertmanager:9093"),
    # meme port, autre destination : c'est un ECHEC, pas un faux positif
    (["http://other-alertmanager:9093/api/v2/alerts"],
     "ECHEC   Prometheus envoie ses alertes a other-alertmanager:9093, pas a alertmanager:9093"),
    ([], "ECHEC   Prometheus n'envoie ses alertes a aucun Alertmanager"),
])
def test_live_check_checks_the_exact_alertmanager_destination(tmp_path, urls, expected):
    server = fake_prometheus(urls)
    try:
        secrets = tmp_path / "secrets"
        secrets.mkdir()
        (secrets / "aiops_read_token").write_text("read-token-value-0123456789abcdef")
        closed = "http://127.0.0.1:9"
        env = {**os.environ, "API_URL": closed, "AM_URL": closed, "DOCKER": "", "PYRUN": "",
               "SECRETS": str(secrets), "PROM_URL": f"http://127.0.0.1:{server.server_address[1]}"}
        env.pop("AM_TARGET", None)
        proc = subprocess.run(["bash", str(NODE0 / "live-check.sh")], env=env, capture_output=True,
                              text=True, timeout=120)
    finally:
        server.shutdown()
    section = proc.stdout[proc.stdout.index("== 3."):proc.stdout.index("== 4.")]
    assert "OK      Prometheus lit /metrics de l'API (cible up)" in section
    assert "OK      3 regles M4 chargees et saines" in section
    assert expected in section, section
    assert proc.returncode == 1  # l'API et Alertmanager sont absents dans ce test


def test_deploy_recreates_containers_and_proves_mounted_files():
    """Le kit est remplace a chaque deploiement : sans --force-recreate, Grafana et Alertmanager
    gardaient l'ANCIEN dossier monte (tableaux et configuration d'avant). Constate sur node0 le 28/12."""
    body = text("deploy.sh")
    assert "up -d --force-recreate" in body
    assert "check_mount aiops-m4-alertmanager-1 /etc/alertmanager/alertmanager.yml" in body
    assert "check_mount aiops-m4-grafana-1 \"/var/lib/grafana/dashboards/" in body


FAKE_DOCKER = """#!/usr/bin/env bash
# faux docker : inspect -> running ; exec <c> cat <chemin> -> contenu de $FAKE_ROOT/<c><chemin>
case "$1" in
  inspect) echo "running restarts=0" ;;
  exec) cat "$FAKE_ROOT/$2$4" ;;
  *) exit 1 ;;
esac
"""


def mount_check_output(tmp_path, stale: bool, remove: tuple[str, ...] = ()):
    root = tmp_path / "project"
    (root / "alerts").mkdir(parents=True)
    (root / "dashboards" / "dashboards").mkdir(parents=True)
    (root / "alerts" / "alertmanager.yml").write_text("route: v2\n")
    for name in ("a.json", "b.json"):
        (root / "dashboards" / "dashboards" / name).write_text('{"v": 2}\n')
    fake = tmp_path / "fake"
    am = fake / "aiops-m4-alertmanager-1" / "etc" / "alertmanager"
    gr = fake / "aiops-m4-grafana-1" / "var" / "lib" / "grafana" / "dashboards"
    am.mkdir(parents=True)
    gr.mkdir(parents=True)
    (am / "alertmanager.yml").write_text("route: v2\n")
    (gr / "a.json").write_text('{"v": 2}\n')
    (gr / "b.json").write_text('{"v": 1}\n' if stale else '{"v": 2}\n')   # ancien tableau monte
    for rel in remove:  # fichier attendu absent (kit ou conteneur)
        (tmp_path / rel).unlink()
    docker = tmp_path / "docker"
    docker.write_text(FAKE_DOCKER)
    docker.chmod(0o755)
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    (secrets / "aiops_read_token").write_text("read-token-value-0123456789abcdef")
    closed = "http://127.0.0.1:9"
    env = {**os.environ, "API_URL": closed, "PROM_URL": closed, "AM_URL": closed, "PYRUN": "",
           "DOCKER": str(docker), "FAKE_ROOT": str(fake), "ROOT": str(root), "SECRETS": str(secrets)}
    proc = subprocess.run(["bash", str(NODE0 / "live-check.sh")], env=env, capture_output=True, text=True, timeout=120)
    return proc.stdout[proc.stdout.index("== 1."):proc.stdout.index("== 2.")]


@pytest.mark.skipif(not POSIX, reason="bash, curl et python3 requis (Linux)")
def test_live_check_detects_a_stale_mounted_dashboard(tmp_path):
    assert "OK      Alertmanager et Grafana lisent les fichiers de la version deployee (configuration + 2 tableaux)" \
        in mount_check_output(tmp_path, False)
    stale = mount_check_output(tmp_path / "stale", True)
    assert "ECHEC   fichiers montes differents de la version deployee : b.json" in stale


@pytest.mark.skipif(not POSIX, reason="bash, curl et python3 requis (Linux)")
@pytest.mark.parametrize("remove,expected", [
    (("project/alerts/alertmanager.yml",), "kit:"),                                        # kit incomplet
    (("project/dashboards/dashboards/b.json",
      "fake/aiops-m4-grafana-1/var/lib/grafana/dashboards/b.json"), None),                 # tableau retire partout : coherent
    (("fake/aiops-m4-grafana-1/var/lib/grafana/dashboards/a.json",),
     "aiops-m4-grafana-1:/var/lib/grafana/dashboards/a.json"),                              # montage manquant
    (("fake/aiops-m4-alertmanager-1/etc/alertmanager/alertmanager.yml",),
     "aiops-m4-alertmanager-1:/etc/alertmanager/alertmanager.yml"),                         # conteneur illisible
    (("project/dashboards/dashboards/a.json", "project/dashboards/dashboards/b.json"),
     "aucun-tableau-dans-"),                                                                 # aucun tableau dans le kit
])
def test_live_check_fails_when_an_expected_file_is_missing(tmp_path, remove, expected):
    """Revue de #98 : un fichier attendu absent ne doit jamais etre ignore (faux OK)."""
    out = mount_check_output(tmp_path, False, remove)
    if expected is None:
        assert "OK      Alertmanager et Grafana lisent les fichiers de la version deployee (configuration + 1 tableaux)" in out
        assert "ECHEC" not in out
    else:
        assert "ECHEC   fichiers attendus absents :" in out and expected in out
        assert "OK      Alertmanager et Grafana" not in out


def test_deploy_never_skips_a_missing_mounted_file():
    """Meme regle dans deploy.sh : kit incomplet, montage illisible ou aucun tableau -> ARRET."""
    body = text("deploy.sh")
    assert "set -euo pipefail" in body
    assert '[ -f "$3" ] || { show_logs; die "fichier du kit absent' in body
    assert 'ne peut pas lire $2 (montage manquant ?)' in body
    assert '[ -e "$f" ] || die "aucun tableau .json' in body
    assert "|| continue" not in text("live-check.sh")
