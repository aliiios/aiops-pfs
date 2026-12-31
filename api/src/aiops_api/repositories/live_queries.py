"""Requetes SQL des vues "En direct" et "Resultats" (lecture seule, compte de l'API).

Tout est filtre et agrege EN SQL (fenetres bornees dans le temps, index sur window_end) :
jamais une table entiere en memoire. Droits utilises : SELECT sur targets, features,
analysis_results, incidents, notifications et la ligne 'incident_worker' de cursors.
"""

from datetime import datetime, timedelta

import psycopg
from psycopg.rows import dict_row

from aiops_api.repositories.fixture_repository import SourceUnavailableError

ETL_DEADLINE_S = 30       # la fenetre W est ecrite vers W+18 s : avant W+30 s elle n'est pas encore due
LIVE_MINUTES = 60          # profondeur des mini-courbes de la vue "En direct"
ML_LOOKBACK_MINUTES = 15   # derniere fenetre ML recherchee dans ce delai
MAX_HISTORY_POINTS = 360   # points maximum d'une courbe de la vue "Resultats"

# Meme regle que services/method_selection.py (worker) : premiere methode exploitable
# (quality valid et decision connue) dans l'ordre isolation_forest, mad, static ;
# a methode egale, l'anomalie l'emporte. -1 = aucun resultat exploitable (jamais "normal").
_DECISION_SQL = """
    SELECT DISTINCT ON (window_end, metric) window_end, metric,
           CASE WHEN NOT (quality = 'valid' AND is_anomaly IS NOT NULL) THEN -1
                WHEN is_anomaly THEN 1 ELSE 0 END AS v
    FROM analysis_results
    WHERE kind = 'anomaly' AND target_id = %(t)s
      AND method IN ('isolation_forest', 'mad', 'static')
      AND window_end > %(start)s AND window_end <= %(end)s
    ORDER BY window_end, metric, (quality = 'valid' AND is_anomaly IS NOT NULL) DESC,
             CASE method WHEN 'isolation_forest' THEN 0 WHEN 'mad' THEN 1 ELSE 2 END,
             is_anomaly DESC NULLS LAST
"""


def due_end(now: datetime, end: datetime) -> datetime:
    """Derniere minute DUE de la periode : la minute `end` ne l'est qu'a partir de end + 30 s.

    Les minutes recues et les minutes attendues sont comptees sur la meme plage (start, due_end] :
    une fenetre ecrite en avance (W+18 s) ne peut donc jamais faire depasser 100 %.
    """
    return end if (now - end).total_seconds() >= ETL_DEADLINE_S else end - timedelta(minutes=1)


def _fetch(conn, sql: str, params: dict | None = None) -> list[dict]:
    return conn.execute(sql, params).fetchall()


def live_rows(conninfo: str, connect_timeout: int) -> dict:
    """Instantane brut pour la vue "En direct" (une seule connexion, requetes bornees)."""
    try:
        with psycopg.connect(conninfo, connect_timeout=connect_timeout, row_factory=dict_row) as conn:
            conn.read_only = True
            now = conn.execute("SELECT now() AS now").fetchone()["now"]
            return {
                "now": now,
                "targets": _fetch(conn, """
                    SELECT target_id, hostname, kind FROM targets WHERE enabled ORDER BY target_id"""),
                # derniere minute de chaque cible : une lecture d'index par cible (LIMIT 1)
                "latest": _fetch(conn, """
                    SELECT t.target_id, f.window_end, f.quality, f.cpu_pct, f.ram_pct, f.disk_pct,
                           f."net_rx_Bps" AS net_rx_bps, f."net_tx_Bps" AS net_tx_bps, f.net_err_ps,
                           f.uptime_s, f.latency_ms, f.err_pct, f.availability
                    FROM targets t LEFT JOIN LATERAL (
                        SELECT * FROM features x WHERE x.target_id = t.target_id
                        ORDER BY x.window_end DESC LIMIT 1) f ON TRUE
                    WHERE t.enabled"""),
                "series": _fetch(conn, f"""
                    SELECT target_id, window_end, cpu_pct, ram_pct, disk_pct, "net_rx_Bps" AS net_rx_bps,
                           "net_tx_Bps" AS net_tx_bps, latency_ms, err_pct, availability
                    FROM features WHERE window_end > now() - interval '{LIVE_MINUTES} minutes'
                    ORDER BY window_end"""),
                "ml_last": conn.execute("SELECT max(window_end) AS w FROM analysis_results").fetchone()["w"],
                "ml_recent": _fetch(conn, f"""
                    SELECT result_id, target_id, window_end, future_ts, kind, metric, method, score,
                           threshold, value, unit, horizon_s, eta_s, model_version, quality, is_anomaly,
                           breach_predicted
                    FROM analysis_results
                    WHERE kind = 'anomaly' AND window_end > now() - interval '{ML_LOOKBACK_MINUTES} minutes'"""),
                "cursor": (conn.execute(
                    "SELECT committed_until FROM cursors WHERE source = 'incident_worker'").fetchone()
                    or {}).get("committed_until"),
                "active": _fetch(conn, """
                    SELECT i.incident_id::text AS incident_id, i.target_id, i.type, i.severity, i.status,
                           i.opened_at, i.reopen_count, i.flapping,
                           -- borne commune : la DERNIERE ouverture ou reouverture (le worker garde la
                           -- premiere ouverture dans opened_at lors d'une reouverture pendant le cooldown)
                           l.last_opened_at,
                           (SELECT min(n.received_at) FROM notifications n
                             WHERE n.incident_id = i.incident_id AND n.status = 'firing'
                               AND n.received_at >= l.last_opened_at) AS notified_at
                    FROM incidents i
                    CROSS JOIN LATERAL (
                        SELECT greatest(i.opened_at, max(e.ts)) AS last_opened_at FROM incident_events e
                        WHERE e.incident_id = i.incident_id AND e.event IN ('opened', 'reopened')) l
                    WHERE i.status IN ('open', 'unknown') ORDER BY i.opened_at"""),
                "recent_incidents": _fetch(conn, """
                    SELECT target_id, type, status, opened_at, resolved_at FROM incidents
                    WHERE opened_at > now() - interval '7 days' OR resolved_at > now() - interval '7 days'
                    ORDER BY greatest(opened_at, coalesce(resolved_at, opened_at)) DESC LIMIT 20"""),
                "notifications": _fetch(conn, """
                    SELECT received_at, status, payload->'alert'->'labels'->>'alertname' AS alertname,
                           payload->'alert'->'labels'->>'target_id' AS target_id,
                           payload->'alert'->'labels'->>'type' AS type
                    FROM notifications ORDER BY received_at DESC LIMIT 20"""),
            }
    except psycopg.Error as exc:
        raise SourceUnavailableError(f"database error: {type(exc).__name__}") from exc


def history_step(hours: int) -> int:
    """Pas d'agregation (s) : multiple d'une minute (les fenetres ne sont jamais coupees), arrondi
    au-dessus pour que la periode, meme decalee par rapport aux intervalles, tienne en
    MAX_HISTORY_POINTS points."""
    step = -(-(hours * 3600) // (MAX_HISTORY_POINTS - 1))
    return max(60, -(-step // 60) * 60)


def history_rows(conninfo: str, connect_timeout: int, target_id: str, hours: int,
                 until: datetime | None = None) -> dict:
    """Courbes agregees, decisions ML par periode et incidents d'une cible sur `hours` heures.

    `until` (optionnel) fixe la fin de la periode (zoom sur un incident passe) ; il est arrondi a la
    minute et ne depasse jamais maintenant. Sans `until`, la periode se termine maintenant.
    """
    step = history_step(hours)
    try:
        with psycopg.connect(conninfo, connect_timeout=connect_timeout, row_factory=dict_row) as conn:
            conn.read_only = True
            now = conn.execute("SELECT now() AS now").fetchone()["now"]
            end = now.replace(second=0, microsecond=0)
            if until is not None:
                end = min(end, until.replace(second=0, microsecond=0))
            start = conn.execute(
                "SELECT %(e)s::timestamptz - make_interval(hours => %(h)s) AS s", {"e": end, "h": hours}
            ).fetchone()["s"]
            # en mode "maintenant", les notifications de la minute en cours comptent aussi
            notif_end = now if until is None or end >= now.replace(second=0, microsecond=0) else end
            params = {"t": target_id, "start": start, "end": end, "step": step, "notif_end": notif_end,
                      "due_end": due_end(now, end)}
            bucket = "to_timestamp(floor(extract(epoch FROM window_end) / %(step)s) * %(step)s)"
            exists = conn.execute(
                "SELECT 1 FROM targets WHERE target_id = %(t)s", params).fetchone() is not None
            return {
                "exists": exists,
                "now": now,
                "start": start,
                "end": end,
                "step": step,
                "points": _fetch(conn, f"""
                    SELECT {bucket} AS t,
                           avg(cpu_pct) AS cpu_avg, max(cpu_pct) AS cpu_max,
                           avg(ram_pct) AS ram_avg, max(ram_pct) AS ram_max,
                           avg(disk_pct) AS disk_avg, max(disk_pct) AS disk_max,
                           avg("net_rx_Bps") AS net_rx_avg, max("net_rx_Bps") AS net_rx_max,
                           avg("net_tx_Bps") AS net_tx_avg, max("net_tx_Bps") AS net_tx_max,
                           avg(net_err_ps) AS net_err_avg, max(net_err_ps) AS net_err_max,
                           avg(latency_ms) AS latency_avg, max(latency_ms) AS latency_max,
                           avg(err_pct) AS err_avg, max(err_pct) AS err_max,
                           avg(availability)::float AS availability_avg, min(availability)::float AS availability_min,
                           (count(*) FILTER (WHERE quality = 'valid'))::float / count(*) AS valid_ratio
                    FROM features
                    WHERE target_id = %(t)s AND window_end > %(start)s AND window_end <= %(end)s
                    GROUP BY 1 ORDER BY 1""", params),
                "due_end": params["due_end"],
                "minutes": conn.execute("""
                    SELECT count(*) AS received, count(*) FILTER (WHERE quality = 'valid') AS valid
                    FROM features
                    WHERE target_id = %(t)s AND window_end > %(start)s AND window_end <= %(due_end)s""",
                    params).fetchone(),
                "anomalies": _fetch(conn, f"""
                    WITH d AS ({_DECISION_SQL})
                    SELECT to_timestamp(floor(extract(epoch FROM window_end) / %(step)s) * %(step)s) AS t,
                           metric, count(*) FILTER (WHERE v = 1) AS anomaly,
                           count(*) FILTER (WHERE v = 0) AS normal, count(*) FILTER (WHERE v = -1) AS missing
                    FROM d GROUP BY 1, 2 ORDER BY 1, 2""", params),
                "anomaly_minutes": conn.execute(f"""
                    WITH d AS ({_DECISION_SQL})
                    SELECT count(DISTINCT window_end) AS n FROM d WHERE v = 1""", params).fetchone()["n"],
                "incidents": _fetch(conn, """
                    SELECT incident_id::text AS incident_id, type, severity, status, opened_at, resolved_at
                    FROM incidents
                    WHERE target_id = %(t)s AND opened_at <= %(end)s
                      AND coalesce(resolved_at, now()) >= %(start)s
                    ORDER BY opened_at""", params),
                "notifications": conn.execute("""
                    SELECT count(*) AS n FROM notifications n JOIN incidents i USING (incident_id)
                    WHERE i.target_id = %(t)s AND n.received_at > %(start)s
                      AND n.received_at <= %(notif_end)s""", params).fetchone()["n"],
            }
    except psycopg.Error as exc:
        raise SourceUnavailableError(f"database error: {type(exc).__name__}") from exc




def db_stats(conninfo: str, connect_timeout: int) -> dict:
    """Volumes recents de chaque table du pipeline (requetes bornees par index sur le temps)."""
    try:
        with psycopg.connect(conninfo, connect_timeout=connect_timeout, row_factory=dict_row) as conn:
            conn.read_only = True
            row = conn.execute("""
                SELECT
                  (SELECT count(*) FROM features WHERE window_end > now() - interval '1 hour') AS features_last_hour,
                  (SELECT count(*) FROM features WHERE window_end > now() - interval '7 days') AS features_7d,
                  (SELECT max(window_end) FROM features) AS last_feature,
                  (SELECT count(*) FROM analysis_results WHERE window_end > now() - interval '1 hour')
                      AS results_last_hour,
                  (SELECT count(*) FROM analysis_results WHERE window_end > now() - interval '7 days') AS results_7d,
                  (SELECT max(window_end) FROM analysis_results) AS last_result,
                  (SELECT count(*) FROM incidents WHERE status IN ('open', 'unknown')) AS incidents_active,
                  (SELECT count(*) FROM incidents WHERE opened_at > now() - interval '7 days') AS incidents_7d,
                  (SELECT count(*) FROM notifications WHERE received_at > now() - interval '24 hours')
                      AS notifications_24h,
                  (SELECT max(received_at) FROM notifications) AS last_notification,
                  (SELECT committed_until FROM cursors WHERE source = 'incident_worker') AS worker_cursor
            """).fetchone()
            return dict(row)
    except psycopg.Error as exc:
        raise SourceUnavailableError(f"database error: {type(exc).__name__}") from exc


# Episodes : minutes ou une mesure s'ecarte nettement de SON comportement habituel sur la periode.
# Ecart = valeur - mediane > max(6 x 1,4826 x MAD, plancher) ; indisponibilite = availability 0.
# Les planchers evitent qu'une cible tres stable (MAD ~ 0) signale le moindre bruit.
EPISODE_METRICS = {  # metrique -> plancher d'ecart (unite de la metrique)
    "cpu_pct": 2.0, "ram_pct": 2.0, "disk_pct": 2.0, "latency_ms": 50.0, "err_pct": 2.0,
}
EPISODE_K = 6.0
MAX_EPISODE_MINUTES = 20000


def episode_rows(conninfo: str, connect_timeout: int, days: int) -> dict:
    """Minutes anormales observees, references par cible, et signaux aval (ML, incidents, notifications)."""
    meds = ", ".join(f"percentile_cont(0.5) WITHIN GROUP (ORDER BY {m}) AS {m}" for m in EPISODE_METRICS)
    mads = ", ".join(f"percentile_cont(0.5) WITHIN GROUP (ORDER BY abs(f.{m} - m.{m})) AS {m}"
                     for m in EPISODE_METRICS)
    devs = ", ".join(
        f"CASE WHEN f.{m} - m.{m} > greatest({EPISODE_K} * 1.4826 * coalesce(d.{m}, 0), {floor}) "
        f"THEN f.{m} END AS {m}"
        for m, floor in EPISODE_METRICS.items())
    any_dev = " OR ".join(f"f.{m} - m.{m} > greatest({EPISODE_K} * 1.4826 * coalesce(d.{m}, 0), {floor})"
                          for m, floor in EPISODE_METRICS.items())
    try:
        with psycopg.connect(conninfo, connect_timeout=connect_timeout, row_factory=dict_row) as conn:
            conn.read_only = True
            now = conn.execute("SELECT now() AS now").fetchone()["now"]
            params = {"days": days}
            win = "window_end > now() - make_interval(days => %(days)s)"
            return {
                "now": now,
                "targets": _fetch(conn, "SELECT target_id, hostname, kind FROM targets WHERE enabled"),
                "baselines": _fetch(conn, f"""
                    SELECT target_id, {meds} FROM features WHERE {win} GROUP BY target_id""", params),
                "minutes": _fetch(conn, f"""
                    WITH f AS (SELECT * FROM features WHERE {win}),
                         m AS (SELECT target_id, {meds} FROM f GROUP BY target_id),
                         d AS (SELECT f.target_id, {mads} FROM f JOIN m USING (target_id) GROUP BY f.target_id)
                    SELECT f.target_id, f.window_end, {devs},
                           CASE WHEN f.availability = 0 THEN 0 END AS availability
                    FROM f JOIN m USING (target_id) JOIN d USING (target_id)
                    WHERE f.availability = 0 OR {any_dev}
                    ORDER BY f.target_id, f.window_end
                    LIMIT {MAX_EPISODE_MINUTES}""", params),
                # decision du worker (methode prioritaire exploitable), seules les anomalies remontent
                "ml": _fetch(conn, f"""
                    SELECT target_id, window_end, metric, method FROM (
                        SELECT DISTINCT ON (target_id, window_end, metric) target_id, window_end, metric,
                               method, is_anomaly
                        FROM analysis_results
                        WHERE kind = 'anomaly' AND {win} AND quality = 'valid' AND is_anomaly IS NOT NULL
                          AND method IN ('isolation_forest', 'mad', 'static')
                        ORDER BY target_id, window_end, metric,
                                 CASE method WHEN 'isolation_forest' THEN 0 WHEN 'mad' THEN 1 ELSE 2 END,
                                 is_anomaly DESC) x
                    WHERE is_anomaly ORDER BY target_id, window_end
                    LIMIT {MAX_EPISODE_MINUTES}""", params),
                "incidents": _fetch(conn, """
                    SELECT incident_id::text AS incident_id, target_id, type, status, opened_at, resolved_at
                    FROM incidents
                    WHERE coalesce(resolved_at, now()) > now() - make_interval(days => %(days)s)
                    ORDER BY opened_at""", params),
                "notifications": _fetch(conn, """
                    SELECT incident_id::text AS incident_id, status, min(received_at) AS first_at
                    FROM notifications
                    WHERE received_at > now() - make_interval(days => %(days)s) AND incident_id IS NOT NULL
                    GROUP BY incident_id, status""", params),
            }
    except psycopg.Error as exc:
        raise SourceUnavailableError(f"database error: {type(exc).__name__}") from exc
