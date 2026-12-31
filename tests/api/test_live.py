"""Vues "En direct" / "Resultats" et interface web M4 (sans base de donnees).

Logique pure de services/live.py (fraicheur, decision ML = regle du worker, trous de mesure),
validation des parametres, securite de l'interface statique (CSP, aucune ressource externe).
"""

import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from aiops_api.deps import DEFAULT_FIXTURES_DIR
from aiops_api.main import UI_DIR, app
from aiops_api.models.result import AnalysisResult
from aiops_api.services import live as svc
from fastapi.testclient import TestClient

client = TestClient(app, headers={"Authorization": "Bearer " + "r" * 32})
NOW = datetime(2026, 12, 28, 12, 0, 40, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def use_repo_fixtures(monkeypatch):
    monkeypatch.delenv("AIOPS_DATABASE_URL", raising=False)
    monkeypatch.delenv("AIOPS_DATABASE_URL_FILE", raising=False)
    monkeypatch.setenv("AIOPS_FIXTURES_DIR", str(DEFAULT_FIXTURES_DIR))


def result(method: str, anomaly: bool | None, minute: int = 0, quality: str = "valid",
           metric: str = "cpu_pct", target: str = "s3.lab-api") -> AnalysisResult:
    w = NOW.replace(second=0) - timedelta(minutes=minute)
    return AnalysisResult(
        result_id=uuid.uuid4(), target_id=target, window_end=w, future_ts=w, kind="anomaly",
        metric=metric, method=method, score=1.0, threshold=1.0, value=None, unit="score",
        horizon_s=0, eta_s=None, model_version="v1", quality=quality, is_anomaly=anomaly,
        breach_predicted=None)


def raw_live(**over) -> dict:
    w = NOW.replace(second=0)
    base = {
        "now": NOW,
        "targets": [{"target_id": "s1.host", "hostname": "node0", "kind": "host"},
                    {"target_id": "s3.lab-api", "hostname": "node2", "kind": "container"}],
        "latest": [{"target_id": "s1.host", "window_end": w, "quality": "valid", "cpu_pct": 0.5,
                    "ram_pct": 2.0, "disk_pct": 6.0, "latency_ms": None, "err_pct": None, "availability": None},
                   {"target_id": "s3.lab-api", "window_end": w, "quality": "valid", "cpu_pct": 99.0,
                    "ram_pct": 6.0, "disk_pct": None, "latency_ms": 3.0, "err_pct": 0.0, "availability": 1}],
        "series": [{"target_id": "s1.host", "window_end": w - timedelta(minutes=2), "cpu_pct": 0.4, "ram_pct": 2.0,
                    "disk_pct": 6.0, "latency_ms": None, "availability": None}],
        "ml_last": w, "cursor": w,
        "active": [], "recent_incidents": [], "notifications": [],
    }
    base.update(over)
    return base


# ---------------------------------------------------------------- logique pure
@pytest.mark.parametrize("age,expected", [
    (None, "missing"), (0, "fresh"), (150, "fresh"), (151, "late"), (300, "late"), (301, "stale")])
def test_collect_freshness_thresholds(age, expected):
    assert svc.freshness(age, "collect") == expected


def test_ml_decision_uses_the_worker_priority_not_the_last_row():
    rows = [result("static", False), result("mad", False), result("isolation_forest", True)]
    (cpu,) = [d for d in svc.build_ml("container", "s3.lab-api", rows) if d.metric == "cpu_pct"]
    assert (cpu.decision, cpu.method) == ("anomaly", "isolation_forest")


def test_ml_decision_only_reads_the_latest_window_and_unusable_rows_are_skipped():
    rows = [result("isolation_forest", True, minute=3),            # fenetre ancienne : ignoree
            result("isolation_forest", None, quality="missing"),   # inexploitable
            result("mad", False)]
    (cpu,) = [d for d in svc.build_ml("container", "s3.lab-api", rows) if d.metric == "cpu_pct"]
    assert (cpu.decision, cpu.method) == ("normal", "mad")


def test_metric_without_any_result_is_missing_never_normal():
    decisions = {d.metric: d for d in svc.build_ml("host", "s1.host", [])}
    assert set(decisions) == {"cpu_pct", "ram_pct", "disk_pct"}
    assert all(d.decision == "missing" and d.method is None for d in decisions.values())


def test_series_keeps_absent_minutes_as_none():
    snap = svc.build_live(raw_live(), [], minutes=5)
    host = next(t for t in snap.targets if t.target_id == "s1.host")
    values = [p.v for p in host.series["cpu_pct"]]
    assert len(values) == 5
    assert values == [None, None, 0.4, None, None]  # une seule minute mesuree : le reste est un trou


def incident(age_s: float, notified_after_s: float | None = None) -> dict:
    opened = NOW - timedelta(seconds=age_s)
    return {"incident_id": "i1", "target_id": "s3.lab-api", "type": "anomaly:cpu_pct", "severity": "warning",
            "status": "open", "opened_at": opened, "reopen_count": 0, "flapping": False,
            "notified_at": None if notified_after_s is None else opened + timedelta(seconds=notified_after_s)}


@pytest.mark.parametrize("age_s,notified,state,freshness", [
    (30, None, "pending", "late"),       # ouvert il y a 30 s, rien recu : attente, jamais "recue"
    (180, None, "pending", "late"),      # encore dans le delai normal
    (181, None, "late", "stale"),        # au-dela : retard signale
    (600, None, "late", "stale"),
    (600, 60, "received", "fresh"),      # notification attestee
])
def test_notification_is_only_received_when_attested(age_s, notified, state, freshness):
    inc = incident(age_s, notified)
    assert svc.notification_state(NOW, inc) == state
    stages = {s.key: s for s in svc.build_pipeline(raw_live(active=[inc]))}
    assert stages["alerting"].freshness == freshness
    assert ("reçue" in stages["alerting"].detail) is False
    assert stages["worker"].detail == "1 incident actif"
    snap = svc.build_live(raw_live(active=[inc]), [], minutes=5)
    lab = next(t for t in snap.targets if t.target_id == "s3.lab-api")
    assert lab.incident.notification == state
    assert (lab.incident.notified_at is None) == (notified is None)


def reopened(notified_at=None) -> dict:
    """Revue M2 : ouverture 10:01, resolution 10:04, reouverture 10:06 ; il est 10:06:30."""
    t = lambda hm: NOW.replace(hour=int(hm[:2]), minute=int(hm[3:]), second=0)  # noqa: E731
    return {"incident_id": "i1", "target_id": "s3.lab-api", "type": "anomaly:cpu_pct", "severity": "warning",
            "status": "open", "opened_at": t("10:01"), "last_opened_at": t("10:06"), "reopen_count": 1,
            "flapping": False, "notified_at": None if notified_at is None else t(notified_at)}


def test_reopened_incident_waits_for_a_new_notification():
    now = NOW.replace(hour=10, minute=6, second=30)
    # la requete SQL ne retient que les firing recus depuis la derniere (re)ouverture : l'ancien firing
    # de 10:02 n'y figure pas -> notified_at None ; le delai de grace part de 10:06 -> attente, pas retard
    assert svc.notification_state(now, reopened()) == "pending"
    assert svc.notification_state(now.replace(minute=9, second=1), reopened()) == "late"
    assert svc.notification_state(now.replace(minute=7), reopened("10:07")) == "received"


def test_alerting_detail_counts_each_notification_state():
    incs = [incident(30), incident(600), incident(600, 60)]
    detail = {s.key: s for s in svc.build_pipeline(raw_live(active=incs))}["alerting"].detail
    assert detail == ("3 incidents actifs : 1 notifié(s), 1 en attente de notification (délai normal 3 min), "
                      "1 sans notification après 3 min")


def test_isolation_forest_alone_is_a_separate_target_level_signal():
    rows = [result("isolation_forest", True, metric="multivariate")]
    snap = svc.build_live(raw_live(), rows, minutes=5)
    lab = next(t for t in snap.targets if t.target_id == "s3.lab-api")
    assert (lab.ml_global.metric, lab.ml_global.decision, lab.ml_global.method) == (
        "multivariate", "anomaly", "isolation_forest")
    # jamais recopie sur les metriques individuelles : elles restent sans decision
    assert all(d.decision == "missing" and d.method is None for d in lab.ml)
    host = next(t for t in snap.targets if t.target_id == "s1.host")
    assert host.ml_global is None  # aucune decision globale pour cette cible : absent, pas "normal"


def test_global_and_metric_decisions_stay_independent():
    rows = [result("isolation_forest", False, metric="multivariate"), result("mad", True, metric="cpu_pct"),
            result("static", False, metric="ram_pct")]
    snap = svc.build_live(raw_live(), rows, minutes=5)
    lab = next(t for t in snap.targets if t.target_id == "s3.lab-api")
    assert lab.ml_global.decision == "normal"
    got = {d.metric: (d.decision, d.method) for d in lab.ml}
    assert got["cpu_pct"] == ("anomaly", "mad") and got["ram_pct"] == ("normal", "static")


def test_events_are_newest_first_and_carry_the_type():
    inc = {"target_id": "s3.lab-api", "type": "availability", "opened_at": NOW - timedelta(minutes=9),
           "resolved_at": NOW - timedelta(minutes=2)}
    notif = {"target_id": "s3.lab-api", "type": "availability", "alertname": "AIOpsIncidentActive",
             "status": "firing", "received_at": NOW - timedelta(minutes=8)}
    events = svc.build_events(raw_live(recent_incidents=[inc], notifications=[notif]))
    assert [e.kind for e in events] == ["incident_resolved", "notification_firing", "incident_opened"]
    assert {e.type for e in events} == {"availability"}


@pytest.mark.parametrize("seconds,expected", [(10, 59), (29, 59), (30, 60), (59, 60)])
def test_last_minute_is_only_expected_once_the_etl_could_write_it(seconds, expected):
    end = NOW.replace(second=0)
    assert svc.expected_minutes(end + timedelta(seconds=seconds), end, 1) == expected


@pytest.mark.parametrize("seconds", [0, 18, 20, 29, 30, 45, 59])
def test_received_and_expected_minutes_use_the_same_range(seconds):
    """Les minutes recues sont comptees jusqu'a due_end, les attendues aussi : jamais > 100 %."""
    from aiops_api.repositories.live_queries import due_end

    end = NOW.replace(second=0)
    now = end + timedelta(seconds=seconds)
    last_due = due_end(now, end)
    # toutes les fenetres de l'heure deja en base, y compris W ecrite a W+18 s
    stored = [end - timedelta(minutes=i) for i in range(60)]
    received = sum(1 for w in stored if end - timedelta(hours=1) < w <= last_due)
    assert received == svc.expected_minutes(now, end, 1)


# ---------------------------------------------------------------- routes
@pytest.mark.parametrize("path", ["/api/v1/live", "/api/v1/history?target_id=s1.host"])
def test_views_require_the_read_token(path):
    assert TestClient(app).get(path).status_code == 401


@pytest.mark.parametrize("path", ["/api/v1/live", "/api/v1/history?target_id=s1.host"])
def test_views_need_postgres_and_say_so(path):
    assert client.get(path).status_code == 503  # fichiers d'exemple : pas de mesures par minute


@pytest.mark.parametrize("query", [
    "target_id=s1.host&hours=0", "target_id=s1.host&hours=169", "target_id=../x&hours=1",
    "hours=1", "target_id=s1.host&until=2026-12-28T12:00:00"])
def test_history_parameters_are_validated(query):
    assert client.get(f"/api/v1/history?{query}").status_code == 422


# ---------------------------------------------------------------- interface statique
def ui_files() -> dict[str, Path]:
    root = Path(UI_DIR)
    return {p.relative_to(root).as_posix(): p for p in root.rglob("*") if p.is_file()}


def test_ui_is_served_with_strict_security_headers():
    r = client.get("/ui/")
    assert r.status_code == 200
    csp = r.headers["content-security-policy"]
    assert "default-src 'none'" in csp and "script-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert "font-src 'self'" in csp
    assert "unsafe" not in csp
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert TestClient(app).get("/ui", follow_redirects=False).headers["location"] == "/ui/"
    types = {".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".woff2": "font/woff2",
             ".html": "text/html"}
    for asset in ui_files():
        r = client.get(f"/ui/{asset}")
        assert r.status_code == 200, asset
        ext = Path(asset).suffix
        if ext in types:  # avec nosniff, un module JS ou une police mal typee serait refusee
            assert r.headers["content-type"].startswith(types[ext]), (asset, r.headers["content-type"])


def test_api_routes_do_not_get_the_ui_headers():
    assert "content-security-policy" not in client.get("/health").headers


def test_ui_files_load_nothing_external_and_never_inject_html():
    files = ui_files()
    expected = {"index.html", "styles.css", "favicon.svg", "js/app.js", "js/core.js", "js/arch.js",
                "js/metrics.js", "js/scenarios.js", "fonts/OFL-IBM-Plex.txt"}
    assert expected <= set(files)
    assert any(name.endswith(".woff2") for name in files)  # polices servies localement, aucun CDN
    texts = {n: p.read_text(encoding="utf-8") for n, p in files.items() if n.endswith((".html", ".css", ".js", ".svg"))}
    for name, text in texts.items():
        urls = re.findall(r"https?://[^\s\"')]+", text)
        assert all(u.startswith("http://www.w3.org/2000/svg") for u in urls), (name, urls)
        assert "@import" not in text and "url(http" not in text, name
    for name, js in texts.items():
        if not name.endswith(".js"):
            continue
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function",
                          "store(\"local\", TOKEN_KEY", "localStorage.setItem"):
            assert forbidden not in js, (name, forbidden)
        # les appels reseau passent tous par api() : meme origine, jeton en en-tete, jamais dans l'URL
        assert "fetch(" not in js or name == "js/core.js", name
    core = texts["js/core.js"]
    assert "Authorization" in core and "token=" not in core
    html = texts["index.html"]
    assert "<script>" not in html and " style=" not in html and " on" + "click=" not in html
    assert '<script type="module" src="js/app.js">' in html
    assert 'type="password"' in html  # le jeton ne s'affiche pas a l'ecran


@pytest.mark.parametrize("hours", range(1, 169))
def test_history_never_exceeds_the_point_budget(hours):
    """Meme decalee par rapport aux intervalles, la periode tient en MAX_HISTORY_POINTS points."""
    from aiops_api.repositories.live_queries import MAX_HISTORY_POINTS, history_step

    step = history_step(hours)
    assert step % 60 == 0 and step >= 60
    buckets = -(-(hours * 3600) // step) + 1  # periode + un intervalle entame au debut
    assert buckets <= MAX_HISTORY_POINTS
    if hours == 1:
        assert step == 60  # 1 h : une mesure par minute (zoom sur un incident)
