"""Episodes observes : ce que les scenarios ont fait aux mesures, et comment la chaine a reagi.

Un episode = des minutes consecutives (trous de MAX_GAP_MIN minutes toleres) ou une mesure
s'ecarte nettement de l'habitude de sa cible (voir live_queries.episode_rows), ou ou le service
est indisponible. A chaque episode on rattache, sans rien inventer :
  - la premiere minute jugee anormale par le ML (meme regle de methode que le worker) ;
  - l'incident du worker ouvert pendant l'episode (ou peu apres), ses recus de notification.
Un incident qui ne recouvre aucun episode est garde ("incident_only") : rien n'est cache.

Ce ne sont PAS les etiquettes officielles des scenarios (table experiment_runs de M2, non lisible
par le role de l'API) : ce sont les effets observes dans les mesures.
"""

from datetime import datetime, timedelta
from statistics import median

from aiops_api.models.topology import (
    Episode,
    EpisodeIncident,
    EpisodeMetric,
    EpisodeMl,
    Episodes,
    EpisodeSummary,
)
from aiops_api.repositories.live_queries import EPISODE_K, EPISODE_METRICS

MAX_GAP_MIN = 3        # minutes normales tolerees a l'interieur d'un episode
MIN_MINUTES = 2        # un ecart d'une seule minute est du bruit (sauf indisponibilite)
LOOKBEHIND = timedelta(minutes=2)    # un incident/ML peut preceder le debut observe (fenetres)
LOOKAHEAD = timedelta(minutes=15)    # ... ou le suivre (attente ML, debounce, notification)
METRIC_KEYS = (*EPISODE_METRICS, "availability")

RULE = (f"minute hors habitude : valeur > mediane de la cible + max({EPISODE_K:g} x 1,4826 x MAD, plancher) "
        f"(planchers : CPU, memoire, disque, erreurs HTTP {EPISODE_METRICS['cpu_pct']:g} pts ; latence "
        f"{EPISODE_METRICS['latency_ms']:g} ms), ou service indisponible ; minutes regroupees si l'ecart "
        f"est de {MAX_GAP_MIN} min au plus ; au moins {MIN_MINUTES} minutes (1 pour une indisponibilite)")


def _segments(rows: list[dict]) -> list[list[dict]]:
    out: list[list[dict]] = []
    for r in rows:  # triees par cible puis minute
        last = out[-1][-1] if out else None
        if (last and last["target_id"] == r["target_id"]
                and r["window_end"] - last["window_end"] <= timedelta(minutes=MAX_GAP_MIN + 1)):
            out[-1].append(r)
        else:
            out.append([r])
    return out


def _secs(a: datetime | None, b: datetime | None) -> float | None:
    return None if a is None or b is None else max(0.0, (b - a).total_seconds())


def _med(values: list[float | None]) -> float | None:
    vals = [v for v in values if v is not None]
    return median(vals) if vals else None


def build_episodes(raw: dict, days: int) -> Episodes:
    now = raw["now"]
    base = {b["target_id"]: {m: (None if b[m] is None else float(b[m])) for m in EPISODE_METRICS}
            for b in raw["baselines"]}
    notif = {}
    for n in raw["notifications"]:
        notif.setdefault(n["incident_id"], {})[n["status"]] = n["first_at"]
    used_incidents: set[str] = set()
    episodes: list[Episode] = []

    def attach(target: str, start: datetime, end: datetime):
        lo, hi = start - LOOKBEHIND, end + LOOKAHEAD
        ml_rows = [m for m in raw["ml"] if m["target_id"] == target and lo <= m["window_end"] <= hi]
        ml = None
        if ml_rows:
            first = min(ml_rows, key=lambda m: m["window_end"])
            ml = EpisodeMl(first_at=first["window_end"], method=first["method"],
                           metrics=sorted({m["metric"] for m in ml_rows}),
                           minutes=len({m["window_end"] for m in ml_rows}))
        inc = next((i for i in raw["incidents"] if i["target_id"] == target
                    and i["incident_id"] not in used_incidents and lo <= i["opened_at"] <= hi), None)
        return ml, inc

    def incident_model(i: dict) -> EpisodeIncident:
        used_incidents.add(i["incident_id"])
        n = notif.get(i["incident_id"], {})
        return EpisodeIncident(incident_id=i["incident_id"], type=i["type"], status=i["status"],
                               opened_at=i["opened_at"], resolved_at=i["resolved_at"],
                               notified_at=n.get("firing"), resolved_notified_at=n.get("resolved"))

    for seg in _segments(raw["minutes"]):
        target = seg[0]["target_id"]
        down = any(r["availability"] == 0 for r in seg)
        if len(seg) < MIN_MINUTES and not down:
            continue
        start, end = seg[0]["window_end"], seg[-1]["window_end"]
        metrics = []
        for m in EPISODE_METRICS:
            vals = [r[m] for r in seg if r[m] is not None]
            if vals:
                metrics.append(EpisodeMetric(metric=m, peak=float(max(vals)), baseline=base.get(target, {}).get(m)))
        if down:
            metrics.insert(0, EpisodeMetric(metric="availability", peak=0.0, baseline=1.0))

        def excess(em: EpisodeMetric) -> float:
            floor = EPISODE_METRICS.get(em.metric, 1.0)
            return (em.peak - (em.baseline or 0)) / floor
        kind = "availability" if down else max(metrics, key=excess).metric
        ml, inc_row = attach(target, start, end)
        inc = incident_model(inc_row) if inc_row else None
        episodes.append(Episode(
            episode_id=f"{target}@{start.isoformat()}", target_id=target, kind=kind, start=start, end=end,
            minutes=len(seg), metrics=metrics, ml=ml, incident=inc,
            detect_s=_secs(start, ml.first_at) if ml else None,
            incident_s=_secs(start, inc.opened_at) if inc else None,
            notify_s=_secs(inc.opened_at, inc.notified_at) if inc else None,
            resolve_s=_secs(inc.opened_at, inc.resolved_at) if inc else None,
        ))

    for i in raw["incidents"]:  # incidents sans episode de mesure : montres tels quels
        if i["incident_id"] in used_incidents:
            continue
        inc = incident_model(i)
        ml, _ = attach(i["target_id"], i["opened_at"], i["resolved_at"] or now)
        episodes.append(Episode(
            episode_id=f"{i['target_id']}@{i['opened_at'].isoformat()}#incident", target_id=i["target_id"],
            kind="incident_only", start=i["opened_at"], end=i["resolved_at"] or now,
            minutes=int(((i["resolved_at"] or now) - i["opened_at"]).total_seconds() // 60) or 1,
            metrics=[], ml=ml, incident=inc, detect_s=None, incident_s=0.0,
            notify_s=_secs(inc.opened_at, inc.notified_at), resolve_s=_secs(inc.opened_at, inc.resolved_at)))

    episodes.sort(key=lambda e: e.start, reverse=True)
    observed = [e for e in episodes if e.kind != "incident_only"]
    summary = EpisodeSummary(
        episodes=len(observed),
        detected_by_ml=sum(1 for e in observed if e.ml),
        with_incident=sum(1 for e in observed if e.incident),
        # chaque etape compte sur les memes pannes observees : la chaine 1 -> 5 ne peut que decroitre
        notified=sum(1 for e in observed if e.incident and e.incident.notified_at),
        resolved=sum(1 for e in observed if e.incident and e.incident.resolved_at),
        median_detect_s=_med([e.detect_s for e in observed]),
        median_incident_s=_med([e.incident_s for e in observed]),
        median_notify_s=_med([e.notify_s for e in observed if e.incident and e.incident.notified_at]),
        median_resolve_s=_med([e.resolve_s for e in observed if e.incident and e.incident.resolved_at]),
        incidents_without_episode=len(episodes) - len(observed),
    )
    return Episodes(generated_at=now, days=days, start=now - timedelta(days=days), end=now, rule=RULE,
                    baselines=base, episodes=episodes, summary=summary)
