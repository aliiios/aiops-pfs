"""Vues /api/v1/topology et /api/v1/episodes (sans base de donnees).

Topologie : Prometheus / Alertmanager / Grafana sont simules par une fonction `fetch` ; on verifie qu'une
source en panne est dite injoignable sans casser le reste, que les valeurs absurdes (NaN, Inf) deviennent
None, et que le cache partage evite de solliciter les sources a chaque rafraichissement de l'ecran.

Episodes : regroupement des minutes anormales, rattachement du modele, de l'incident et des notifications,
et chaine de resume qui ne peut que decroitre (1 panne observee -> detectee -> incident -> notifiee -> resolue).
"""

from datetime import datetime, timedelta, timezone

import pytest
from aiops_api.deps import DEFAULT_FIXTURES_DIR
from aiops_api.main import app
from aiops_api.services import topology as topo
from aiops_api.services.episodes import build_episodes
from fastapi.testclient import TestClient

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
PROM, AM, GRAF = "http://prometheus:9090", "http://alertmanager:9093", "http://grafana:3000"


@pytest.fixture(autouse=True)
def use_repo_fixtures(monkeypatch):
    monkeypatch.delenv("AIOPS_DATABASE_URL", raising=False)
    monkeypatch.delenv("AIOPS_DATABASE_URL_FILE", raising=False)
    monkeypatch.setenv("AIOPS_FIXTURES_DIR", str(DEFAULT_FIXTURES_DIR))
    from aiops_api.routes import live as live_routes

    monkeypatch.setattr(live_routes, "_topology", topo.TopologyService())  # cache neuf, aucune source


# ---------------------------------------------------------------- topologie
def vec(*items):
    return {"status": "success", "data": {"resultType": "vector",
                                          "result": [{"metric": m, "value": [0, v]} for m, v in items]}}


def fake_sources(calls=None, prom_down=False, am_down=False):
    def fetch(url, params):
        if calls is not None:
            calls.append(url)
        if url.startswith(PROM):
            if prom_down:
                raise OSError("connection refused")
            if url.endswith("/api/v1/targets"):
                return {"data": {"activeTargets": [
                    {"labels": {"job": "app", "target_id": "s3.lab-api", "instance": "10.10.1.3:8081"},
                     "health": "up", "lastScrape": "2026-12-30T11:59:58Z", "lastScrapeDuration": 0.004,
                     "scrapeInterval": "15s", "lastError": ""},
                    {"labels": {"job": "node", "target_id": "s2.host", "instance": "10.10.1.2:9100"},
                     "health": "down", "lastScrape": "0001-01-01T00:00:00Z", "scrapeInterval": "1m",
                     "lastError": "context deadline exceeded"},
                    {"labels": {"job": "x"}, "health": "weird", "scrapeInterval": "abc"}]}}
            if url.endswith("/api/v1/rules"):
                return {"data": {"groups": [{"name": "aiops-incidents", "rules": [
                    {"type": "alerting", "name": "AIOpsIncidentActive", "state": "firing", "health": "ok",
                     "alerts": [{}, {}]},
                    {"type": "recording", "name": "aiops:cpu_pct"}]}]}}
            q = params.get("query", "")
            if q == topo.LIVE_QUERY:
                return vec(({"__name__": "aiops:cpu_pct", "target_id": "s3.lab-api"}, "98.5"),
                           ({"__name__": "aiops:latency_ms", "target_id": "s3.lab-api"}, "NaN"),
                           ({"__name__": "aiops:cpu_pct"}, "1"))  # sans target_id : ignore
            if q.startswith("probe_success"):
                return vec(({"target_id": "s3.lab-api"}, "1"))
            if q.startswith("probe_duration_seconds"):
                return vec(({"target_id": "s3.lab-api"}, "0.0042"))
            if q == "prometheus_tsdb_head_series":
                return vec(({}, "18000"))
            if "samples_appended" in q:
                return vec(({}, "+Inf"))
            if "aiops_etl" in q:
                return {"status": "error"}  # requete optionnelle en echec : Prometheus reste joignable
            return vec()
        if url.startswith(AM):
            if am_down:
                raise TimeoutError
            if url.endswith("/status"):
                return {"uptime": "2026-12-30T08:00:00.000Z"}
            return [{"labels": {"alertname": "AIOpsIncidentActive"}}, {"labels": {"alertname": "AIOpsIncidentActive"}}]
        if url.startswith(GRAF):
            return {"database": "ok", "version": "13.3.0"}
        raise AssertionError(url)
    return fetch


def service(fetch, clock=lambda: 0.0):
    return topo.TopologyService(fetch=fetch, prometheus_url=PROM, alertmanager_url=AM, grafana_url=GRAF, clock=clock)


STATS = {"features_last_hour": 240, "features_7d": 40000, "results_last_hour": 800, "results_7d": 11000,
         "incidents_active": 1, "incidents_7d": 9, "notifications_24h": 4, "last_feature": NOW,
         "last_result": NOW, "last_notification": NOW, "worker_cursor": NOW}


def test_topology_reports_each_source():
    t = service(fake_sources()).snapshot(lambda: STATS)
    p = t.prometheus
    assert p.reachable and p.error is None
    lab, node1, odd = p.targets
    assert (lab.health, lab.interval_s, lab.last_error) == ("up", 15.0, None)
    assert (node1.health, node1.last_scrape, node1.interval_s) == ("down", None, None)  # "1m" : pas devine
    assert odd.health == "unknown" and odd.interval_s is None
    assert [(r.name, r.state, r.active) for r in p.rules] == [("AIOpsIncidentActive", "firing", 2)]
    assert p.live == {"s3.lab-api": {"cpu_pct": 98.5, "latency_ms": None}}  # NaN -> None, sans cible ignoree
    assert p.probe_success == {"s3.lab-api": 1.0} and p.probe_ms["s3.lab-api"] == pytest.approx(4.2)
    assert p.head_series == 18000 and p.samples_per_s is None and p.etl_cursor_age_s is None
    assert t.alertmanager.reachable and t.alertmanager.active_alerts == 2
    assert t.alertmanager.alert_names == ["AIOpsIncidentActive"]
    assert t.grafana.database_ok and t.grafana.version == "13.3.0"
    assert t.database.reachable and t.database.incidents_active == 1


def test_one_source_down_does_not_hide_the_others():
    def broken_db():
        from aiops_api.repositories.fixture_repository import SourceUnavailableError
        raise SourceUnavailableError("down")

    t = service(fake_sources(prom_down=True, am_down=True)).snapshot(broken_db)
    assert not t.prometheus.reachable and "injoignable" in t.prometheus.error
    assert "connection refused" not in t.prometheus.error  # seulement le type d'erreur, pas son detail
    assert not t.alertmanager.reachable
    assert t.grafana.reachable
    assert not t.database.reachable


def test_unconfigured_sources_are_said_so():
    t = topo.TopologyService(fetch=fake_sources()).snapshot(lambda: STATS)
    assert not t.prometheus.reachable and "non configure" in t.prometheus.error
    assert not t.alertmanager.reachable and not t.grafana.reachable


def test_topology_is_cached_between_screen_refreshes():
    calls, now = [], [100.0]
    svc = service(fake_sources(calls), clock=lambda: now[0])
    first = svc.snapshot(lambda: STATS)
    n = len(calls)
    now[0] += topo.CACHE_TTL_S - 0.1
    assert svc.snapshot(lambda: STATS) is first and len(calls) == n
    now[0] += 0.2
    assert svc.snapshot(lambda: STATS) is not first and len(calls) == 2 * n


def test_oversized_answers_are_refused(monkeypatch):
    class Big:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n):
            return b"x" * n

    monkeypatch.setattr(topo._OPENER, "open", lambda *a, **k: Big())
    with pytest.raises(ValueError):
        topo._http_get_json(PROM + "/api/v1/targets", {})


def test_from_environment_strips_trailing_slashes(monkeypatch):
    monkeypatch.setenv("PROMETHEUS_URL", PROM + "/")
    monkeypatch.setenv("ALERTMANAGER_URL", "")
    monkeypatch.delenv("GRAFANA_URL", raising=False)
    s = topo.from_environment()
    assert (s._prom, s._am, s._grafana) == (PROM, None, None)


# ---------------------------------------------------------------- episodes
def minute(target, m, **values):
    row = {"target_id": target, "window_end": NOW - timedelta(minutes=m), "availability": None,
           "cpu_pct": None, "ram_pct": None, "disk_pct": None, "latency_ms": None, "err_pct": None}
    row.update(values)
    return row


def raw(minutes, ml=(), incidents=(), notifications=()):
    base = {"target_id": "s3.lab-api", "cpu_pct": 1.5, "ram_pct": 20.0, "disk_pct": None,
            "latency_ms": 3.0, "err_pct": 0.0}
    return {"now": NOW, "targets": [], "baselines": [base],
            "minutes": sorted(minutes, key=lambda r: (r["target_id"], r["window_end"])),
            "ml": list(ml), "incidents": list(incidents), "notifications": list(notifications)}


def incident(iid, opened_min, resolved_min=None, target="s3.lab-api", typ="anomaly:cpu_pct"):
    return {"incident_id": iid, "target_id": target, "type": typ, "status": "resolved" if resolved_min else "open",
            "opened_at": NOW - timedelta(minutes=opened_min),
            "resolved_at": None if resolved_min is None else NOW - timedelta(minutes=resolved_min)}


def test_a_cpu_fault_is_followed_through_the_whole_chain():
    mins = [minute("s3.lab-api", m, cpu_pct=99.0) for m in (30, 29, 28, 27, 25)]  # trou de 1 min toleree
    r = raw(mins,
            ml=[{"target_id": "s3.lab-api", "window_end": NOW - timedelta(minutes=28), "metric": "cpu_pct",
                 "method": "mad"},
                {"target_id": "s3.lab-api", "window_end": NOW - timedelta(minutes=27), "metric": "multivariate",
                 "method": "isolation_forest"}],
            incidents=[incident("i1", 27, 15)],
            notifications=[{"incident_id": "i1", "status": "firing", "first_at": NOW - timedelta(minutes=26)},
                           {"incident_id": "i1", "status": "resolved", "first_at": NOW - timedelta(minutes=14)}])
    out = build_episodes(r, 7)
    (ep,) = out.episodes
    assert (ep.kind, ep.minutes, ep.metrics[0].peak, ep.metrics[0].baseline) == ("cpu_pct", 5, 99.0, 1.5)
    assert ep.ml.method == "mad" and ep.ml.metrics == ["cpu_pct", "multivariate"] and ep.ml.minutes == 2
    assert (ep.detect_s, ep.incident_s, ep.notify_s, ep.resolve_s) == (120, 180, 60, 720)
    assert ep.incident.resolved_notified_at == NOW - timedelta(minutes=14)
    s = out.summary
    assert (s.episodes, s.detected_by_ml, s.with_incident, s.notified, s.resolved) == (1, 1, 1, 1, 1)


def test_noise_and_gaps_split_episodes_correctly():
    mins = [minute("s3.lab-api", 50, cpu_pct=40.0)]                                # 1 minute : bruit
    mins += [minute("s3.lab-api", m, latency_ms=900.0) for m in (40, 39)]          # episode A
    mins += [minute("s3.lab-api", m, latency_ms=900.0) for m in (34, 33)]          # 5 min plus tard : B
    mins += [minute("s1.host", 20, availability=0)]                                # 1 minute d'arret : garde
    out = build_episodes(raw(mins), 7)
    assert [(e.target_id, e.kind, e.minutes) for e in out.episodes] == [
        ("s1.host", "availability", 1), ("s3.lab-api", "latency_ms", 2), ("s3.lab-api", "latency_ms", 2)]
    assert out.summary.episodes == 3 and out.summary.with_incident == 0
    assert out.summary.median_detect_s is None


def test_the_main_metric_is_the_largest_relative_excess():
    # +10 points de RAM (plancher 2) contre +60 ms de latence (plancher 50) : la RAM domine
    mins = [minute("s3.lab-api", m, ram_pct=30.0, latency_ms=63.0) for m in (10, 9)]
    (ep,) = build_episodes(raw(mins), 7).episodes
    assert ep.kind == "ram_pct"


def test_an_incident_is_attached_once_and_the_rest_is_shown_apart():
    mins = [minute("s3.lab-api", m, cpu_pct=99.0) for m in (30, 29)]
    mins += [minute("s3.lab-api", m, cpu_pct=99.0) for m in (24, 23)]
    out = build_episodes(raw(mins, incidents=[incident("i1", 28), incident("i2", 300, 290, target="s2.host")]), 7)
    observed = [e for e in out.episodes if e.kind != "incident_only"]
    assert [e.incident.incident_id if e.incident else None for e in observed] == [None, "i1"]
    only = [e for e in out.episodes if e.kind == "incident_only"]
    assert [e.incident.incident_id for e in only] == ["i2"] and only[0].minutes == 10
    s = out.summary
    assert (s.episodes, s.with_incident, s.notified, s.resolved, s.incidents_without_episode) == (2, 1, 0, 0, 1)


def test_summary_chain_never_increases():
    mins = [minute("s3.lab-api", m, cpu_pct=99.0) for m in (30, 29)]
    incs = [incident("i1", 29, 10), incident("i2", 500, 400, target="s2.host")]
    notes = [{"incident_id": i, "status": "firing", "first_at": NOW - timedelta(minutes=5)} for i in ("i1", "i2")]
    s = build_episodes(raw(mins, incidents=incs, notifications=notes), 7).summary
    assert s.episodes >= s.with_incident >= s.notified and s.with_incident >= s.resolved
    assert (s.notified, s.resolved, s.incidents_without_episode) == (1, 1, 1)


# ---------------------------------------------------------------- routes
def test_new_views_require_the_read_token():
    for path in ("/api/v1/topology", "/api/v1/episodes"):
        assert TestClient(app).get(path).status_code == 401


def test_episodes_need_postgres_and_days_are_bounded():
    c = TestClient(app, headers={"Authorization": "Bearer " + "r" * 32})
    assert c.get("/api/v1/episodes").status_code == 503
    for bad in ("0", "8", "x"):
        assert c.get(f"/api/v1/episodes?days={bad}").status_code == 422


def test_topology_always_answers_even_without_database():
    c = TestClient(app, headers={"Authorization": "Bearer " + "r" * 32})
    r = c.get("/api/v1/topology")
    assert r.status_code == 200
    assert r.json()["database"]["reachable"] is False
