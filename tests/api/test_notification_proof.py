"""La preuve de notification (scripts/m4/notification_proof.py) doit tester la VRAIE configuration
de main : seules les adresses reseau changent. Ces tests cassent si la config derive."""

import copy
import importlib.util
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "m4" / "notification_proof.py"


def load_script():
    spec = importlib.util.spec_from_file_location("notification_proof", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_prometheus_config_keeps_main_job_and_rules(tmp_path):
    proof = load_script()
    cfg = yaml.safe_load(proof.prometheus_config(tmp_path, 18000, 19093).read_text())
    main = yaml.safe_load((REPO / "monitoring/prometheus/prometheus.yml").read_text())
    main_job = next(j for j in main["scrape_configs"] if j["job_name"] == "aiops-api")

    [job] = cfg["scrape_configs"]
    expected = copy.deepcopy(main_job)
    for sc in expected["static_configs"]:
        sc["targets"] = ["127.0.0.1:18000"]
    assert job == expected  # meme job (honor_labels, labels...), seule l'adresse change
    assert cfg["global"] == main["global"]
    assert cfg["alerting"]["alertmanagers"][0]["static_configs"][0]["targets"] == ["127.0.0.1:19093"]
    [rules] = cfg["rule_files"]
    assert Path(rules).read_bytes() == (REPO / "alerts/rules/incidents.yml").read_bytes()


def test_alertmanager_config_only_rewrites_url_and_token_file(tmp_path):
    proof = load_script()
    token = tmp_path / "token"
    cfg = yaml.safe_load(proof.alertmanager_config(tmp_path, 18000, token).read_text())
    main = yaml.safe_load((REPO / "alerts/alertmanager.yml").read_text())

    hooks = [h for r in cfg["receivers"] for h in r.get("webhook_configs", [])]
    assert hooks, "aucun webhook dans alertmanager.yml"
    for hook in hooks:
        assert hook["url"] == "http://127.0.0.1:18000/internal/v1/notifications"
        assert hook["http_config"]["authorization"]["credentials_file"] == str(token)
    # tout le reste (route, group_by, delais, inhibitions, send_resolved) est identique a main
    for r in (cfg, main):
        for receiver in r["receivers"]:
            for hook in receiver.get("webhook_configs", []):
                hook["url"] = "X"
                hook["http_config"]["authorization"]["credentials_file"] = "X"
    assert cfg == main


def test_proof_targets_a_catalog_host():
    proof = load_script()
    seed = (REPO / "data/catalog/seed_targets.sql").read_text()
    assert f"'{proof.TARGET}'" in seed and proof.TARGET.endswith(".host")
