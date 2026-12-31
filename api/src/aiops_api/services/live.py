"""Construction des vues "En direct" et "Resultats" a partir des lignes brutes (logique pure, testee).

- Fraicheur de chaque etape du pipeline avec des seuils derives du calendrier d'une minute
  (ETL W+18 s, ML W+30 s, worker W+40 s, attente ML 3 min) : jamais "frais" sans donnee.
- Decision ML d'une cible et d'une metrique : la MEME fonction que le worker (select_signal).
- Absence de donnee : None / "missing", jamais 0 ni "normal".
"""

from collections import defaultdict
from datetime import datetime, timedelta

from aiops_api.models.live import (
    ActiveIncident,
    AnomalyBucket,
    FeedEvent,
    History,
    HistoryPoint,
    HistoryStats,
    IncidentSpan,
    LiveSnapshot,
    MetricPoint,
    MlDecision,
    Stage,
    TargetLive,
)
from aiops_api.models.result import AnalysisResult
from aiops_api.repositories.live_queries import due_end
from aiops_api.services.method_selection import select_signal

# Metriques utiles par type de cible (contrat contracts/metric.yml)
METRICS = {
    "host": ("cpu_pct", "ram_pct", "disk_pct"),
    "container": ("cpu_pct", "ram_pct", "latency_ms", "err_pct", "availability"),
}
SERIES = {"host": ("cpu_pct", "ram_pct", "disk_pct", "net_rx_bps", "net_tx_bps"),
          "container": ("cpu_pct", "ram_pct", "latency_ms", "err_pct", "availability")}
# Valeurs instantanees affichees (derniere minute) : toutes les mesures utiles du profil.
VALUES = {"host": ("cpu_pct", "ram_pct", "disk_pct", "net_rx_bps", "net_tx_bps", "net_err_ps", "uptime_s"),
          "container": ("cpu_pct", "ram_pct", "latency_ms", "err_pct", "availability")}

# Seuils (secondes) : (frais jusqu'a, en retard jusqu'a) ; au-dela : "stale".
FRESHNESS = {"collect": (150, 300), "ml": (150, 300), "worker": (240, 420)}
NOTIFY_GRACE_S = 180  # delai normal entre l'ouverture et la notification (evaluation + group_wait)
GLOBAL_METRIC = "multivariate"  # Isolation Forest juge toute la cible : signal a part, jamais par metrique


def notification_state(now: datetime, incident: dict) -> str:
    """'received' seulement si une notification est attestee ; sinon attente puis retard."""
    if incident.get("notified_at") is not None:
        return "received"
    since = incident.get("last_opened_at") or incident["opened_at"]  # derniere (re)ouverture
    return "pending" if (_age(now, since) or 0) <= NOTIFY_GRACE_S else "late"


def _incidents(n: int) -> str:
    return "aucun incident actif" if n == 0 else "1 incident actif" if n == 1 else f"{n} incidents actifs"


def freshness(age_s: float | None, key: str) -> str:
    if age_s is None:
        return "missing"
    fresh, late = FRESHNESS[key]
    return "fresh" if age_s <= fresh else "late" if age_s <= late else "stale"


def _age(now: datetime, at: datetime | None) -> float | None:
    return None if at is None else max(0.0, (now - at).total_seconds())


def _metrics_for(kind: str) -> tuple[str, ...]:
    return METRICS.get(kind, METRICS["container"])


def _series_for(kind: str) -> tuple[str, ...]:
    return SERIES.get(kind, SERIES["container"])


def build_pipeline(raw: dict) -> list[Stage]:
    now = raw["now"]
    latest = [r for r in raw["latest"] if r.get("window_end") is not None]
    collect_at = max((r["window_end"] for r in latest), default=None)
    fresh_targets = sum(1 for r in latest if (_age(now, r["window_end"]) or 1e9) <= FRESHNESS["collect"][1])
    total = len(raw["targets"])
    ml_at = raw["ml_last"]
    cursor = raw["cursor"]
    active = raw["active"]
    states = [notification_state(now, i) for i in active]
    received, pending, late = (states.count(k) for k in ("received", "pending", "late"))
    last_notif = raw["notifications"][0]["received_at"] if raw["notifications"] else None
    if not active:
        alert_state, alert_detail = "fresh", "aucun incident actif : rien à notifier"
    else:
        parts = []
        if received:
            parts.append(f"{received} notifié(s)")
        if pending:
            parts.append(f"{pending} en attente de notification (délai normal {NOTIFY_GRACE_S // 60} min)")
        if late:
            parts.append(f"{late} sans notification après {NOTIFY_GRACE_S // 60} min")
        alert_state = "stale" if late else "late" if pending else "fresh"
        alert_detail = f"{_incidents(len(active))} : " + ", ".join(parts)
    return [
        Stage(key="collect", label="Collecte et agrégation par minute", owner="M1+M2",
              last_at=collect_at, age_s=_age(now, collect_at),
              freshness=freshness(_age(now, collect_at), "collect"),
              detail=f"{fresh_targets}/{total} cibles à jour"),
        Stage(key="ml", label="Détection et prévision (ML)", owner="M3",
              last_at=ml_at, age_s=_age(now, ml_at), freshness=freshness(_age(now, ml_at), "ml"),
              detail="dernière minute analysée" if ml_at else "aucun résultat ML en base"),
        Stage(key="worker", label="Worker d'incidents", owner="M4",
              last_at=cursor, age_s=_age(now, cursor), freshness=freshness(_age(now, cursor), "worker"),
              detail=_incidents(len(active))),
        Stage(key="alerting", label="Alertes et notifications", owner="M4",
              last_at=last_notif, age_s=_age(now, last_notif), freshness=alert_state, detail=alert_detail),
    ]


def _decide(metric: str, rows: list[AnalysisResult]) -> MlDecision:
    """Derniere fenetre analysee d'une cle metrique, decision du worker (select_signal)."""
    if not rows:
        return MlDecision(metric=metric, decision="missing", method=None, window_end=None)
    last = max(r.window_end for r in rows)
    signal, chosen = select_signal([r for r in rows if r.window_end == last])
    decision = {"abnormal": "anomaly", "normal": "normal"}.get(signal, "missing")
    return MlDecision(metric=metric, decision=decision, method=chosen.method if chosen else None,
                      window_end=last)


def _by_metric(target_id: str, recent: list[AnalysisResult]) -> dict[str, list[AnalysisResult]]:
    by_metric: dict[str, list[AnalysisResult]] = defaultdict(list)
    for r in recent:
        if r.target_id == target_id:
            by_metric[r.metric].append(r)
    return by_metric


def build_ml(kind: str, target_id: str, recent: list[AnalysisResult]) -> list[MlDecision]:
    """Decisions par metrique du profil (MAD, seuil statique...). Le signal global d'Isolation
    Forest ('multivariate') n'y est jamais recopie : voir build_ml_global."""
    by_metric = _by_metric(target_id, recent)
    return [_decide(metric, by_metric.get(metric, [])) for metric in _metrics_for(kind)]


def build_ml_global(target_id: str, recent: list[AnalysisResult]) -> MlDecision | None:
    """Decision globale de la cible (Isolation Forest) : la meme cle 'multivariate' que le worker."""
    rows = _by_metric(target_id, recent).get(GLOBAL_METRIC, [])
    return _decide(GLOBAL_METRIC, rows) if rows else None


def build_series(now: datetime, kind: str, target_id: str, rows: list[dict], minutes: int) -> dict:
    """Une valeur par minute sur `minutes` minutes ; minute absente = None (trou visible)."""
    end = now.replace(second=0, microsecond=0)
    grid = [end - timedelta(minutes=minutes - 1 - i) for i in range(minutes)]
    values = {r["window_end"]: r for r in rows if r["target_id"] == target_id}
    series = {}
    for metric in _series_for(kind):
        points = []
        for t in grid:
            v = values.get(t, {}).get(metric)
            points.append(MetricPoint(t=t, v=None if v is None else float(v)))
        series[metric] = points
    return series


def build_events(raw: dict, limit: int = 15) -> list[FeedEvent]:
    events = []
    for i in raw["recent_incidents"]:
        events.append(FeedEvent(at=i["opened_at"], kind="incident_opened", target_id=i["target_id"],
                                type=i["type"], label=f"Incident ouvert : {i['type']}"))
        if i["resolved_at"]:
            events.append(FeedEvent(at=i["resolved_at"], kind="incident_resolved", target_id=i["target_id"],
                                    type=i["type"], label=f"Incident résolu : {i['type']}"))
    for n in raw["notifications"]:
        what = n["alertname"] or "alerte"
        detail = f" ({n['type']})" if n["type"] else ""
        events.append(FeedEvent(
            at=n["received_at"],
            kind="notification_firing" if n["status"] == "firing" else "notification_resolved",
            target_id=n["target_id"], type=n["type"],
            label=("Notification envoyée : " if n["status"] == "firing" else "Fin d'alerte notifiée : ")
            + what + detail))
    events.sort(key=lambda e: e.at, reverse=True)
    return events[:limit]


def build_live(raw: dict, recent: list[AnalysisResult], minutes: int) -> LiveSnapshot:
    now = raw["now"]
    latest = {r["target_id"]: r for r in raw["latest"]}
    active = {}
    for i in raw["active"]:
        active.setdefault(i["target_id"], i)  # le plus ancien incident actif de la cible
    targets = []
    for t in raw["targets"]:
        kind = t["kind"] if t["kind"] == "host" else "container"
        last = latest.get(t["target_id"], {})
        inc = active.get(t["target_id"])
        targets.append(TargetLive(
            target_id=t["target_id"], hostname=t["hostname"], kind=t["kind"],
            window_end=last.get("window_end"), quality=last.get("quality"),
            values={m: (None if last.get(m) is None else float(last[m])) for m in VALUES[kind]},
            series=build_series(now, kind, t["target_id"], raw["series"], minutes),
            ml=build_ml(kind, t["target_id"], recent),
            ml_global=build_ml_global(t["target_id"], recent),
            incident=None if inc is None else ActiveIncident(
                incident_id=inc["incident_id"], type=inc["type"], severity=inc["severity"],
                status=inc["status"], opened_at=inc["opened_at"], reopen_count=inc["reopen_count"],
                flapping=inc["flapping"], notification=notification_state(now, inc),
                last_opened_at=inc.get("last_opened_at") or inc["opened_at"],
                notified_at=inc.get("notified_at")),
        ))
    return LiveSnapshot(generated_at=now, pipeline=build_pipeline(raw), targets=targets,
                        events=build_events(raw))


def expected_minutes(now: datetime, end: datetime, hours: int) -> int:
    """Minutes attendues sur (start, due_end] : la meme plage que les minutes recues (due_end)."""
    return hours * 60 - int((end - due_end(now, end)).total_seconds() // 60)


def build_history(raw: dict, target_id: str, hours: int) -> History:
    def num(v):
        return None if v is None else float(v)

    incidents = [IncidentSpan(**i) for i in raw["incidents"]]
    durations = [(i.resolved_at - i.opened_at).total_seconds() for i in incidents if i.resolved_at]
    return History(
        target_id=target_id, hours=hours, step_s=raw["step"], start=raw["start"], end=raw["end"],
        points=[HistoryPoint(t=p["t"], **{k: num(v) for k, v in p.items() if k != "t"})
                for p in raw["points"]],
        anomalies=[AnomalyBucket(**a) for a in raw["anomalies"]],
        incidents=incidents,
        stats=HistoryStats(
            minutes_expected=expected_minutes(raw["now"], raw["end"], hours),
            minutes_received=raw["minutes"]["received"],
            minutes_valid=raw["minutes"]["valid"],
            anomaly_minutes=raw["anomaly_minutes"],
            incidents=len(incidents),
            incidents_resolved=len(durations),
            mean_incident_duration_s=(sum(durations) / len(durations)) if durations else None,
            notifications=raw["notifications"],
        ),
    )
