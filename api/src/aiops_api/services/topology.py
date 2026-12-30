"""Etat en direct de chaque composant de l'architecture, pour la vue "Architecture".

Sources, toutes INTERNES et fixees par configuration (aucune URL fournie par le navigateur) :
- Prometheus (PROMETHEUS_URL)   : cibles collectees, regles d'alerte, valeurs a 15 s, sondes ;
- Alertmanager (ALERTMANAGER_URL) : alertes recues ;
- Grafana (GRAFANA_URL)            : route publique /api/health (version, acces a sa base) ;
- PostgreSQL (lu par le depot)    : volumes ecrits par l'ETL, le ML, le worker et le webhook.

Chaque source est interrogee avec un delai court ; une source injoignable donne `reachable=False`
et des valeurs None (jamais un etat sain invente). Le resultat est garde 5 s en memoire : dix
ecrans ouverts ne font pas dix fois plus de requetes vers Prometheus.
"""

import json
import logging
import os
import threading
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from aiops_api.models.topology import (
    AlertmanagerState,
    DatabaseState,
    GrafanaState,
    PrometheusState,
    RuleState,
    ScrapeTarget,
    Topology,
)

log = logging.getLogger("aiops.topology")

CACHE_TTL_S = 5.0
TIMEOUT_S = 2.5
MAX_BODY_BYTES = 8 * 1024 * 1024  # une reponse plus grosse est anormale : refusee
# Valeurs a 15 s des regles d'enregistrement de M1 (meme nom, meme target_id que les features).
LIVE_QUERY = '{__name__=~"aiops:(cpu_pct|ram_pct|disk_pct|latency_ms|err_pct|availability)"}'
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # reseau prive : pas de proxy

Fetch = Callable[[str, dict[str, str]], Any]


def _http_get_json(url: str, params: dict[str, str]) -> Any:
    full = f"{url}?{urllib.parse.urlencode(params)}" if params else url
    with _OPENER.open(full, timeout=TIMEOUT_S) as response:  # noqa: S310 - URL de configuration
        body = response.read(MAX_BODY_BYTES + 1)
    if len(body) > MAX_BODY_BYTES:
        raise ValueError("response too large")
    return json.loads(body.decode("utf-8"))


def _num(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None  # NaN / Inf -> None


def _ts(v: Any) -> datetime | None:
    if not isinstance(v, str) or v.startswith("0001-"):
        return None
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None


def _vector(fetch: Fetch, base: str, query: str) -> list[dict]:
    data = fetch(f"{base}/api/v1/query", {"query": query})
    if data.get("status") != "success":
        raise ValueError("prometheus query failed")
    return data["data"]["result"]


def collect_prometheus(base: str | None, fetch: Fetch) -> PrometheusState:
    if not base:
        return PrometheusState(reachable=False, error="PROMETHEUS_URL non configure")
    try:
        targets_raw = fetch(f"{base}/api/v1/targets", {"state": "active"})["data"]["activeTargets"]
        rules_raw = fetch(f"{base}/api/v1/rules", {"type": "alert"})["data"]["groups"]
    except Exception as exc:  # noqa: BLE001 - toute erreur reseau/format = injoignable
        log.warning("prometheus unreachable: %s", type(exc).__name__)
        return PrometheusState(reachable=False, error=f"injoignable ({type(exc).__name__})")

    targets = []
    for t in targets_raw:
        labels = t.get("labels", {})
        interval = str(t.get("scrapeInterval", "15s"))
        targets.append(ScrapeTarget(
            job=labels.get("job", "?"),
            target_id=labels.get("target_id"),
            instance=labels.get("instance", ""),
            health=t.get("health", "unknown") if t.get("health") in ("up", "down") else "unknown",
            last_scrape=_ts(t.get("lastScrape")),
            scrape_duration_s=_num(t.get("lastScrapeDuration")),
            interval_s=_num(interval[:-1]) if interval.endswith("s") else None,
            last_error=(t.get("lastError") or None),
        ))
    rules = [RuleState(group=g.get("name", "?"), name=r.get("name", "?"), state=r.get("state", "inactive"),
                       health=r.get("health", "unknown"), active=len(r.get("alerts", [])))
             for g in rules_raw for r in g.get("rules", []) if r.get("type") == "alerting"]

    def safe(query: str) -> list[dict]:
        try:
            return _vector(fetch, base, query)
        except Exception:  # noqa: BLE001 - une requete optionnelle ne rend pas Prometheus injoignable
            return []

    def scalar(query: str) -> float | None:
        res = safe(query)
        return _num(res[0]["value"][1]) if res else None

    live: dict[str, dict[str, float | None]] = {}
    for r in safe(LIVE_QUERY):
        tid = r["metric"].get("target_id")
        if tid:
            live.setdefault(tid, {})[r["metric"]["__name__"].split(":", 1)[1]] = _num(r["value"][1])
    probes = {}
    for r in safe('probe_success{job="blackbox"}'):
        tid = r["metric"].get("target_id")
        if tid:
            probes[tid] = _num(r["value"][1])
    probe_ms = {r["metric"].get("target_id"): (_num(r["value"][1]) or 0) * 1000
                for r in safe('probe_duration_seconds{job="blackbox"}') if r["metric"].get("target_id")}
    return PrometheusState(
        reachable=True,
        targets=targets,
        rules=rules,
        head_series=scalar("prometheus_tsdb_head_series"),
        samples_per_s=scalar("sum(rate(prometheus_tsdb_head_samples_appended_total[2m]))"),
        live=live,
        probe_success=probes,
        probe_ms={k: v for k, v in probe_ms.items() if k},
        etl_cursor_age_s=scalar("max(aiops_etl_cursor_freshness_seconds)"),
        etl_stale=scalar("max(aiops_etl_stale)"),
    )


def collect_alertmanager(base: str | None, fetch: Fetch) -> AlertmanagerState:
    if not base:
        return AlertmanagerState(reachable=False, error="ALERTMANAGER_URL non configure")
    try:
        status = fetch(f"{base}/api/v2/status", {})
        alerts = fetch(f"{base}/api/v2/alerts", {"active": "true", "silenced": "false", "inhibited": "false"})
    except Exception as exc:  # noqa: BLE001
        log.warning("alertmanager unreachable: %s", type(exc).__name__)
        return AlertmanagerState(reachable=False, error=f"injoignable ({type(exc).__name__})")
    names = sorted({a.get("labels", {}).get("alertname", "?") for a in alerts if isinstance(a, dict)})
    return AlertmanagerState(reachable=True, started_at=_ts(status.get("uptime")), active_alerts=len(alerts),
                             alert_names=names)


def collect_grafana(base: str | None, fetch: Fetch) -> GrafanaState:
    if not base:
        return GrafanaState(reachable=False, error="GRAFANA_URL non configure")
    try:
        health = fetch(f"{base}/api/health", {})  # route publique de Grafana, sans identifiant
    except Exception as exc:  # noqa: BLE001
        return GrafanaState(reachable=False, error=f"injoignable ({type(exc).__name__})")
    return GrafanaState(reachable=True, version=health.get("version"), database_ok=health.get("database") == "ok")


class TopologyService:
    """Assemble l'etat des composants ; resultat partage pendant CACHE_TTL_S secondes."""

    def __init__(self, fetch: Fetch = _http_get_json,
                 prometheus_url: str | None = None, alertmanager_url: str | None = None,
                 grafana_url: str | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._fetch = fetch
        self._prom = prometheus_url
        self._am = alertmanager_url
        self._grafana = grafana_url
        self._clock = clock
        self._lock = threading.Lock()
        self._cached: tuple[float, Topology] | None = None

    def snapshot(self, db_stats: Callable[[], dict]) -> Topology:
        with self._lock:
            if self._cached and self._clock() - self._cached[0] < CACHE_TTL_S:
                return self._cached[1]
            try:
                db = DatabaseState(reachable=True, **db_stats())
            except Exception as exc:  # noqa: BLE001 - la base peut etre coupee : on le dit
                log.warning("database stats unavailable: %s", type(exc).__name__)
                db = DatabaseState(reachable=False)
            topo = Topology(
                generated_at=datetime.now(UTC),
                prometheus=collect_prometheus(self._prom, self._fetch),
                alertmanager=collect_alertmanager(self._am, self._fetch),
                grafana=collect_grafana(self._grafana, self._fetch),
                database=db,
            )
            self._cached = (self._clock(), topo)
            return topo


def from_environment() -> TopologyService:
    return TopologyService(prometheus_url=(os.environ.get("PROMETHEUS_URL") or "").rstrip("/") or None,
                           alertmanager_url=(os.environ.get("ALERTMANAGER_URL") or "").rstrip("/") or None,
                           grafana_url=(os.environ.get("GRAFANA_URL") or "").rstrip("/") or None)
