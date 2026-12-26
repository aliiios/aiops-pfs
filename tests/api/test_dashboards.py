"""Grafana as Code : coherence des dashboards et requetes SQL (M4).

- Sans base : JSON valides, uid uniques, chaque source utilisee est provisionnee.
- Avec AIOPS_TEST_DATABASE_URL : CHAQUE requete SQL des dashboards (panneaux et
  variables) est executee avec le role aiops_grafana sur les vues reelles,
  apres remplacement des macros Grafana ; les compteurs sont verifies sur des
  donnees connues.
"""

import json
import os
import re
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
DASH_DIR = REPO / "dashboards" / "dashboards"
PROV_DIR = REPO / "dashboards" / "provisioning" / "datasources"
SPECIAL_UIDS = {"-- Mixed --", "-- Grafana --", "-- Dashboard --"}


def dashboards() -> dict[str, dict]:
    return {p.name: json.loads(p.read_text(encoding="utf-8")) for p in sorted(DASH_DIR.glob("*.json"))}


def provisioned_uids() -> set[str]:
    uids = set()
    for p in PROV_DIR.glob("*.yml"):
        for ds in yaml.safe_load(p.read_text(encoding="utf-8"))["datasources"]:
            uids.add(ds["uid"])
    return uids


def all_panels(dash: dict):
    for p in dash.get("panels", []):
        yield p
        yield from p.get("panels", [])


def sql_queries(dash: dict) -> list[tuple[str, str]]:
    out = []
    for p in all_panels(dash):
        for t in p.get("targets", []):
            if "rawSql" in t:
                out.append((f"{p.get('title')}/{t['refId']}", t["rawSql"]))
    for v in dash.get("templating", {}).get("list", []):
        if v.get("datasource", {}).get("uid") == "aiops-postgres":
            out.append((f"variable {v['name']}", v["query"]))
    return out


# --- sans base ---------------------------------------------------------------

def test_dashboard_uids_are_unique():
    uids = [d["uid"] for d in dashboards().values()]
    assert len(uids) == len(set(uids))
    assert "aiops-incidents" in uids


def test_every_datasource_used_is_provisioned():
    provisioned = provisioned_uids()
    assert {"aiops-prometheus", "aiops-postgres"} <= provisioned
    for name, dash in dashboards().items():
        for p in all_panels(dash):
            for obj in [p, *p.get("targets", [])]:
                uid = obj.get("datasource", {}).get("uid")
                if uid is not None:
                    assert uid in provisioned | SPECIAL_UIDS, f"{name}: {p.get('title')} -> {uid}"


def test_postgres_datasource_has_no_secret_in_git():
    cfg = yaml.safe_load((PROV_DIR / "postgres.yml").read_text(encoding="utf-8"))
    (ds,) = cfg["datasources"]
    assert ds["secureJsonData"]["password"] == "${AIOPS_PG_GRAFANA_PASSWORD}"
    assert ds["user"] == "${AIOPS_PG_GRAFANA_USER}"
    assert ds["jsonData"]["database"] == "aiops"


def test_incidents_dashboard_reads_only_views():
    for label, raw in sql_queries(dashboards()["aiops-incidents.json"]):
        tables = re.findall(r"\bFROM\s+(\w+)", raw, flags=re.IGNORECASE)
        assert tables and all(t.startswith("v_") for t in tables), f"{label}: {tables}"


def test_overview_links_to_incidents_dashboard():
    links = [link["url"] for link in dashboards()["aiops-overview.json"]["links"]]
    assert "/d/aiops-incidents" in links


# --- avec base (role aiops_grafana) -------------------------------------------

ADMIN_URL = os.environ.get("AIOPS_TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not ADMIN_URL, reason="AIOPS_TEST_DATABASE_URL not set")


def sqlstring(value: str) -> str:
    """Format Grafana ${var:sqlstring} : entoure de quotes et double les quotes internes."""
    return "'" + value.replace("'", "''") + "'"


def render(raw: str, target: str = "s1.host", metric: str = "cpu_pct") -> str:
    """Remplace les macros et variables comme le ferait Grafana (periode : 7 derniers jours)."""
    raw = re.sub(
        r"\$__timeFilter\((\w+(?:\.\w+)?)\)",
        r"\1 BETWEEN now() - interval '7 days' AND now() + interval '1 day'",
        raw,
    )
    raw = raw.replace("${target:sqlstring}", sqlstring(target))
    raw = raw.replace("${metric:sqlstring}", sqlstring(metric))
    assert "$" not in raw, raw
    return raw


@pytest.fixture
def grafana_db():
    import psycopg
    from psycopg.conninfo import make_conninfo

    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        for table in ("incident_events", "notifications", "incidents", "analysis_results"):
            admin.execute(f"DELETE FROM {table}")
        admin.execute("""
            INSERT INTO analysis_results (result_id, target_id, window_end, future_ts, model_version,
                kind, metric, method, unit, quality, score, threshold, horizon_s, is_anomaly)
            VALUES
              (gen_random_uuid(), 's1.host', date_trunc('minute', now()) - interval '2 min',
               date_trunc('minute', now()) - interval '2 min', 'v1', 'anomaly', 'cpu_pct', 'static',
               'score', 'valid', 0.9, 0.5, 0, true),
              (gen_random_uuid(), 's1.host', date_trunc('minute', now()) - interval '2 min',
               date_trunc('minute', now()) - interval '2 min', 'v1', 'anomaly', 'cpu_pct', 'isolation_forest',
               'score', 'valid', 0.2, 0.5, 0, false),
              (gen_random_uuid(), 's1.host', date_trunc('minute', now()) - interval '1 min',
               date_trunc('minute', now()) - interval '1 min', 'v1', 'anomaly', 'cpu_pct', 'static',
               'score', 'missing', NULL, NULL, 0, NULL)""")
        admin.execute("""
            INSERT INTO analysis_results (result_id, target_id, window_end, future_ts, model_version,
                kind, metric, method, unit, quality, value, threshold, horizon_s, breach_predicted)
            VALUES (gen_random_uuid(), 's1.host', date_trunc('minute', now()) - interval '2 min',
                    date_trunc('minute', now()) + interval '3 min', 'v1', 'forecast', 'disk_pct',
                    'linear', 'pct', 'valid', 92.0, 90.0, 300, true)""")
        admin.execute("""
            INSERT INTO incidents (incident_id, target_id, type, severity, status, reason, opened_at,
                                   updated_at, resolved_at, reopen_count, flapping)
            VALUES
              (gen_random_uuid(), 's1.host', 'anomaly:cpu_pct', 'warning', 'open', 'abnormal_detected',
               now() - interval '10 min', now() - interval '1 min', NULL, 3, true),
              (gen_random_uuid(), 's2.host', 'anomaly:ram_pct', 'warning', 'unknown', 'stale_data',
               now() - interval '20 min', now() - interval '2 min', NULL, 0, false),
              (gen_random_uuid(), 's3.host', 'forecast:disk_pct', 'warning', 'resolved', 'recovered',
               now() - interval '2 hours', now() - interval '1 hour', now() - interval '1 hour', 0, false)""")
        with psycopg.connect(make_conninfo(ADMIN_URL, options="-c role=aiops_grafana")) as conn:
            yield conn
        for table in ("incident_events", "notifications", "incidents", "analysis_results"):
            admin.execute(f"DELETE FROM {table}")


@needs_db
def test_every_sql_query_runs_with_grafana_role(grafana_db):
    for name, dash in dashboards().items():
        for label, raw in sql_queries(dash):
            try:
                grafana_db.execute(render(raw)).fetchall()
            except Exception as exc:  # noqa: BLE001 - message clair pour le relecteur
                pytest.fail(f"{name} / {label}: {exc}")


@needs_db
def test_incident_counters_on_known_data(grafana_db):
    dash = dashboards()["aiops-incidents.json"]
    queries = dict(sql_queries(dash))

    def scalar(label):
        return grafana_db.execute(render(queries[label])).fetchone()[0]

    assert scalar("Incidents ouverts/A") == 1
    assert scalar("Incidents inconnus/A") == 1
    assert scalar("Instables (flapping)/A") == 1
    assert scalar("Resolus sur la periode/A") == 1
    active = grafana_db.execute(render(queries["Incidents actifs/A"])).fetchall()
    assert len(active) == 2
    static = grafana_db.execute(render(queries["Score static ($metric) : distance au seuil/A"])).fetchall()
    assert [m[1] for m in static] == ["static"]                       # missing exclu
    learned = grafana_db.execute(render(queries["Score ML ($metric) : mad, isolation_forest/A"])).fetchall()
    assert [m[1] for m in learned] == ["isolation_forest"]
    age = scalar("Fraicheur ML/A")
    assert 0 <= age < 180
    forecast = grafana_db.execute(render(queries["Disque : reel (Prometheus) vs prevu a +5 min (ML)/B"])).fetchall()
    assert [(f[1], f[2]) for f in forecast] == [("prevu linear", 92.0)]
    targets = grafana_db.execute(render(queries["variable target"])).fetchall()
    assert targets == [("s1.host",)]


@needs_db
def test_grafana_role_cannot_write(grafana_db):
    import psycopg

    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        grafana_db.execute("DELETE FROM incidents")


def test_unknown_is_never_shown_as_healthy():
    """Sans donnee (noValue), un compteur ne doit jamais etre vert : seul 0 l'est."""
    for p in all_panels(dashboards()["aiops-incidents.json"]):
        if p["type"] != "stat":
            continue
        d = p["fieldConfig"]["defaults"]
        assert d["thresholds"]["steps"][0]["color"] not in ("green", "semi-dark-green", "light-green"), p["title"]
        if p["title"] == "Fraicheur ML":
            assert d["mappings"][0]["options"]["result"]["color"] == "red"   # aucun resultat = rouge
            continue
        zero = d["mappings"][0]["options"]["0"]
        assert zero["color"] == "green", p["title"]


def test_incident_counters_are_guarded_by_ml_freshness():
    """Review M1 sur #52 : un 0 n'est affiche que si les donnees ML sont fraiches."""
    for p in all_panels(dashboards()["aiops-incidents.json"]):
        if p["type"] == "stat" and p["title"] != "Fraicheur ML":
            raw = p["targets"][0]["rawSql"]
            assert "max(window_end) FROM v_results" in raw and "CASE WHEN" in raw, p["title"]
            assert p["fieldConfig"]["defaults"]["noValue"].startswith("UNKNOWN")


@needs_db
def test_stale_or_absent_ml_data_never_shows_zero(grafana_db):
    """ML arrete (dernier resultat vieux de 2 h) ou jamais lance : compteurs NULL, pas 0."""
    import psycopg

    queries = dict(sql_queries(dashboards()["aiops-incidents.json"]))
    counters = ["Incidents ouverts/A", "Incidents inconnus/A", "Instables (flapping)/A",
                "Resolus sur la periode/A"]
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        admin.execute("UPDATE analysis_results SET window_end = window_end - interval '2 hours', "
                      "future_ts = future_ts - interval '2 hours'")
        for label in counters:
            assert grafana_db.execute(render(queries[label])).fetchone()[0] is None, label
        assert grafana_db.execute(render(queries["Fraicheur ML/A"])).fetchone()[0] > 180

        admin.execute("DELETE FROM analysis_results")
        for label in counters:
            assert grafana_db.execute(render(queries[label])).fetchone()[0] is None, label
        assert grafana_db.execute(render(queries["Fraicheur ML/A"])).fetchone()[0] is None


def test_template_variables_are_always_sql_escaped():
    """Auto-relecture : une variable modifiable dans l'URL ne doit jamais etre collee brute dans le SQL."""
    for name, dash in dashboards().items():
        for label, raw in sql_queries(dash):
            unsafe = re.findall(r"(?<!\{)\$(target|metric)\b", raw)
            assert not unsafe, f"{name} / {label}: ${unsafe} sans :sqlstring"


@needs_db
def test_sql_injection_through_url_variable_is_harmless(grafana_db):
    """var-target=x' OR '1'='1 dans l'URL : traite comme un simple texte, aucune ligne."""
    queries = dict(sql_queries(dashboards()["aiops-incidents.json"]))
    evil = "x' OR '1'='1"
    for label in ("Derniers resultats ML ($target)/A", "variable metric",
                  "Score static ($metric) : distance au seuil/A"):
        rows = grafana_db.execute(render(queries[label], target=evil, metric=evil)).fetchall()
        assert rows == [], label
