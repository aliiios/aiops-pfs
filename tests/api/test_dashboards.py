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


def test_dashboards_read_only_views():
    """Grafana ne lit que les vues en lecture seule de M2 (jamais une table), dans les 3 tableaux.
    Les noms definis dans un WITH (requete intermediaire) ne sont pas des tables."""
    for name, dash in dashboards().items():
        for label, raw in sql_queries(dash):
            ctes = set(re.findall(r"(\w+)\s+AS\s*\(", raw, flags=re.IGNORECASE))
            tables = [t for t in re.findall(r"\b(?:FROM|JOIN)\s+(\w+)", raw, flags=re.IGNORECASE)
                      if t.lower() not in {c.lower() for c in ctes}]
            assert tables and all(t.startswith("v_") for t in tables), f"{name} / {label}: {tables}"


def test_overview_links_to_incidents_dashboard():
    links = [link["url"] for link in dashboards()["aiops-overview.json"]["links"]]
    assert "/d/aiops-incidents" in links


# --- avec base (role aiops_grafana) -------------------------------------------

ADMIN_URL = os.environ.get("AIOPS_TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not ADMIN_URL, reason="AIOPS_TEST_DATABASE_URL not set")


def sqlstring(value: str) -> str:
    """Format Grafana ${var:sqlstring} : entoure de quotes et double les quotes internes."""
    return "'" + value.replace("'", "''") + "'"


def render(raw: str, target: str = "s1.host", metric: str = "cpu_pct", hostname: str = "node0") -> str:
    """Remplace les macros et variables comme le ferait Grafana (periode : 7 derniers jours)."""
    raw = re.sub(
        r"\$__timeFilter\((\w+(?:\.\w+)?)\)",
        r"\1 BETWEEN now() - interval '7 days' AND now() + interval '1 day'",
        raw,
    )
    raw = raw.replace("$__timeFrom()", "(now() - interval '7 days')")
    raw = raw.replace("$__timeTo()", "now()")
    raw = raw.replace("$__interval_ms", "60000")
    raw = raw.replace("${target:sqlstring}", sqlstring(target))
    raw = raw.replace("${metric:sqlstring}", sqlstring(metric))
    raw = raw.replace("${hostname:sqlstring}", sqlstring(hostname))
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
            unsafe = re.findall(r"(?<!\{)\$(target|metric|hostname)\b", raw)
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


# --- v1 des tableaux : ecarts avec les maquettes (grafana-mockups.md) corriges ----------------

def test_plan_panels_exist():
    """Chaque panneau prevu par les maquettes existe (Ecrans 1, 2 et 3)."""
    titles = {name: {p.get("title") for p in all_panels(dash)} for name, dash in dashboards().items()}
    assert {"Incidents ouverts", "Derniers incidents (10 plus recents)"} <= titles["aiops-overview.json"]
    assert {"Decision du modele M3 par minute (methode retenue comme le worker)",
            "Incidents de ce serveur (periode)"} <= titles["aiops-host-detail.json"]
    assert "Frise des incidents (une ligne par cible et type)" in titles["aiops-incidents.json"]


def test_lab_application_cpu_has_a_history_curve():
    """Le CPU de l'application de lab doit etre visible dans le TEMPS (courbe), pas seulement sa valeur
    actuelle : c'est la que les scenarios de pression (100 % de sa limite) se voient."""
    curves = [p for p in all_panels(dashboards()["aiops-overview.json"]) if p.get("type") == "timeseries"
              and any('aiops:cpu_pct{target_id="s3.lab-api"}' in t.get("expr", "") for t in p.get("targets", []))]
    assert curves, "aucune courbe CPU pour s3.lab-api"
    defaults = curves[0]["fieldConfig"]["defaults"]
    assert (defaults["unit"], defaults["min"], defaults["max"]) == ("percent", 0, 100)


def test_no_outdated_placeholder_text():
    for name, dash in dashboards().items():
        for p in all_panels(dash):
            text = (p.get("title") or "") + p.get("options", {}).get("content", "")
            for stale in ("A venir", "arriveront avec PostgreSQL", "ajoutes quand la base"):
                assert stale not in text, f"{name}: {p.get('title')}"


def test_panels_do_not_overlap_and_ids_are_unique():
    for name, dash in dashboards().items():
        ids = [p["id"] for p in all_panels(dash)]
        assert len(ids) == len(set(ids)), name
        boxes = [(p["id"], p["gridPos"]) for p in dash.get("panels", []) if "gridPos" in p]
        for i, (a, ga) in enumerate(boxes):
            assert ga["x"] + ga["w"] <= 24, f"{name}: panneau {a} deborde"
            for b, gb in boxes[i + 1:]:
                overlap_x = ga["x"] < gb["x"] + gb["w"] and gb["x"] < ga["x"] + ga["w"]
                overlap_y = ga["y"] < gb["y"] + gb["h"] and gb["y"] < ga["y"] + ga["h"]
                assert not (overlap_x and overlap_y), f"{name}: panneaux {a} et {b} se chevauchent"


def test_all_dashboards_link_to_each_other():
    expected = {"/d/aiops-overview", "/d/aiops-host-detail", "/d/aiops-incidents"}
    for name, dash in dashboards().items():
        links = {link["url"] for link in dash.get("links", [])}
        assert expected - {f"/d/{dash['uid']}"} <= links, name


def test_every_incident_counter_is_guarded_and_never_green_without_data():
    """Regles des compteurs du tableau Incidents appliquees aussi au compteur de la Vue globale."""
    for name in ("aiops-overview.json", "aiops-incidents.json"):
        for p in all_panels(dashboards()[name]):
            if p["type"] != "stat" or p.get("datasource", {}).get("uid") != "aiops-postgres" or p["title"] == "Fraicheur ML":
                continue
            raw = p["targets"][0]["rawSql"]
            assert "max(window_end) FROM v_results" in raw and "CASE WHEN" in raw, f"{name}: {p['title']}"
            d = p["fieldConfig"]["defaults"]
            assert d["noValue"].startswith("UNKNOWN"), p["title"]
            assert d["thresholds"]["steps"][0]["color"] not in ("green", "semi-dark-green", "light-green")


def test_tables_show_severity():
    for name, dash in dashboards().items():
        for p in all_panels(dash):
            if p["type"] == "table" and "FROM v_incidents" in p["targets"][0]["rawSql"]:
                assert 'AS "Gravite"' in p["targets"][0]["rawSql"], f"{name}: {p['title']}"


def queries_of(name):
    return dict(sql_queries(dashboards()[name]))


@needs_db
def test_overview_incident_panels_on_known_data(grafana_db):
    q = queries_of("aiops-overview.json")
    assert grafana_db.execute(render(q["Incidents ouverts/A"])).fetchone()[0] == 1
    rows = grafana_db.execute(render(q["Derniers incidents (10 plus recents)/A"])).fetchall()
    assert [r[1] for r in rows] == ["s1.host", "s2.host", "s3.host"]      # du plus recent au plus ancien
    assert [r[3] for r in rows] == ["warning"] * 3


@needs_db
def test_host_ml_timeline_applies_the_worker_method_priority(grafana_db):
    """Meme regle que method_selection.py : isolation_forest avant static ; sans resultat valide -> -1
    (jamais normal)."""
    q = queries_of("aiops-host-detail.json")
    rows = grafana_db.execute(render(q["Decision du modele M3 par minute (methode retenue comme le worker)/A"])).fetchall()
    assert [(r[1], r[2]) for r in rows] == [("s1.host / cpu_pct", 0), ("s1.host / cpu_pct", -1)]
    assert grafana_db.execute(render(q["Decision du modele M3 par minute (methode retenue comme le worker)/A"],
                                     hostname="node1")).fetchall() == []
    forecast = grafana_db.execute(render(q[
        "Disque % (/srv/aiops) : reel, prevision du modele M3 a +5 min, tendance simple (seuil 80 %)/C"])).fetchall()
    assert [(f[1], f[2]) for f in forecast] == [("Prevision M3 +5 min", 92.0)]
    incidents = grafana_db.execute(render(q["Incidents de ce serveur (periode)/A"])).fetchall()
    assert [i[0] for i in incidents] == ["s1.host"]
    assert len(grafana_db.execute(render(q["Incidents de ce serveur (periode)/A"], hostname="node2")).fetchall()) == 1


@needs_db
def test_incident_timeline_marks_exactly_the_active_minutes(grafana_db):
    q = queries_of("aiops-incidents.json")
    rows = grafana_db.execute(render(q["Frise des incidents (une ligne par cible et type)/A"])).fetchall()
    keys = {r[1] for r in rows}
    assert keys == {"s1.host / anomaly:cpu_pct", "s2.host / anomaly:ram_pct", "s3.host / forecast:disk_pct"}
    active = {k: sum(1 for r in rows if r[1] == k and r[2] == 1) for k in keys}
    assert 10 <= active["s1.host / anomaly:cpu_pct"] <= 12       # ouvert il y a 10 min, toujours actif
    assert 20 <= active["s2.host / anomaly:ram_pct"] <= 22
    assert 60 <= active["s3.host / forecast:disk_pct"] <= 62     # de -2 h a -1 h, puis resolu
    last = max(r[0] for r in rows)
    assert [r[2] for r in rows if r[0] == last and r[1].startswith("s3.host")] == [0]


@needs_db
def test_hostname_variable_injection_is_harmless(grafana_db):
    q = queries_of("aiops-host-detail.json")
    evil = "x' OR '1'='1"
    for label in ("Decision du modele M3 par minute (methode retenue comme le worker)/A",
                  "Incidents de ce serveur (periode)/A"):
        assert grafana_db.execute(render(q[label], hostname=evil)).fetchall() == [], label


# --- grafana-check.sh : execution des requetes par le vrai Grafana (teste ici contre un faux Grafana) ---

import os as _os  # noqa: E402
import shutil as _shutil  # noqa: E402
import subprocess as _subprocess  # noqa: E402

CHECK = REPO / "dashboards" / "grafana-check.sh"
POSIX = _os.name != "nt" and _shutil.which("bash") and _shutil.which("curl") and _shutil.which("python3")


def fake_grafana(error_for: str | None = None):
    import json as _json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = _json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.headers.get("Authorization"), body))
            q = body["queries"][0]
            text = q.get("rawSql") or q.get("expr") or ""
            result = {"frames": [{"data": {"values": [[1, 2, 3]]}}]}
            if error_for and error_for in text:
                result = {"error": "simulated rejection"}
            data = _json.dumps({"results": {q["refId"]: result}}).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, received


def run_check(tmp_path, server):
    pw = tmp_path / "pw"
    pw.write_text("grafana-test-password-123")
    env = {**_os.environ, "GRAFANA_URL": f"http://127.0.0.1:{server.server_address[1]}", "PASSWORD_FILE": str(pw)}
    return _subprocess.run(["bash", str(CHECK), str(DASH_DIR)], env=env, capture_output=True, text=True, timeout=300)


def expected_query_count():
    return sum(1 for d in dashboards().values() for p in all_panels(d) for t in p.get("targets", [])
               if "rawSql" in t or "expr" in t)


@pytest.mark.skipif(not POSIX, reason="bash, curl et python3 requis (Linux)")
def test_grafana_check_sends_every_query_with_variables_resolved(tmp_path):
    server, received = fake_grafana()
    try:
        proc = run_check(tmp_path, server)
    finally:
        server.shutdown()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "GRAFANA : TOUTES LES REQUETES ACCEPTEES" in proc.stdout
    assert len(received) == expected_query_count()
    for auth, body in received:
        assert auth and auth.startswith("Basic ")                      # identifiants envoyes par curl -K -
        q = body["queries"][0]
        text = q.get("rawSql") or q.get("expr")
        leftovers = re.findall(r"\$(?!__)\{?\w+", text)                 # seules les macros Grafana $__ restent
        assert not leftovers, (leftovers, text)
    assert "grafana-test-password-123" not in proc.stdout + proc.stderr


@pytest.mark.skipif(not POSIX, reason="bash, curl et python3 requis (Linux)")
def test_grafana_check_fails_when_grafana_rejects_a_query(tmp_path):
    server, _ = fake_grafana(error_for="generate_series")
    try:
        proc = run_check(tmp_path, server)
    finally:
        server.shutdown()
    assert proc.returncode == 1
    assert "ECHEC   aiops-incidents | Frise des incidents" in proc.stdout
    assert "GRAFANA : 1 REQUETE(S) EN ECHEC" in proc.stdout


def test_grafana_check_is_read_only():
    body = CHECK.read_text(encoding="utf-8")
    assert "/api/ds/query" in body and "-K -" in body
    for forbidden in ("/api/dashboards", "-X DELETE", "-X PUT", "/api/datasources", "/api/folders"):
        assert forbidden not in body, forbidden


def test_curve_legends_never_squeeze_the_curve():
    """Retour de l'apercu sur node0 : une legende a droite ecrasait la courbe. Toujours en dessous."""
    for name, dash in dashboards().items():
        for p in all_panels(dash):
            if p["type"] == "timeseries":
                assert p["options"]["legend"].get("placement") == "bottom", f"{name}: {p['title']}"


def test_availability_and_errors_share_one_percent_axis():
    """Retour de l'apercu : deux axes (% a gauche, 0-1 a droite) rendaient le panneau confus."""
    panel = next(p for p in all_panels(dashboards()["aiops-overview.json"])
                 if p.get("title") == "Disponibilite et erreurs HTTP (%)")
    assert panel["targets"][0]["expr"].startswith("100 * aiops:availability")
    assert panel["fieldConfig"]["defaults"]["unit"] == "percent"
    for override in panel["fieldConfig"]["overrides"]:
        for prop in override["properties"]:
            assert prop["id"] != "custom.axisPlacement"
