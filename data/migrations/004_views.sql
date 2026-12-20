BEGIN;

SET LOCAL ROLE aiops_migrate;

-- =====================================================
-- VUE 1 : Dernier état connu de chaque cible
-- =====================================================

CREATE VIEW public.v_target_health AS
SELECT
    t.target_id,
    t.host_id,
    t.hostname,
    t.service_id,
    t.kind,
    t.env,
    t.enabled,

    f.window_end,
    f.cpu_pct,
    f.ram_pct,
    f.disk_pct,
    f."net_rx_Bps",
    f."net_tx_Bps",
    f.net_err_ps,
    f.uptime_s,
    f.latency_ms,
    f.err_pct,
    f.availability,
    f.quality,
    f.counts,
    f.ingested_at,

    EXTRACT(
        EPOCH FROM (NOW() - f.window_end)
    ) AS data_age_s,

    CASE
        WHEN NOT t.enabled THEN 'disabled'
        WHEN f.window_end IS NULL THEN 'no_data'
        WHEN f.window_end > NOW() THEN 'future'
        WHEN f.window_end < NOW() - INTERVAL '120 seconds'
            THEN 'stale'
        ELSE 'fresh'
    END AS freshness

FROM public.targets AS t

LEFT JOIN LATERAL (
    SELECT *
    FROM public.features AS f
    WHERE f.target_id = t.target_id
    ORDER BY f.window_end DESC
    LIMIT 1
) AS f ON TRUE;


-- =====================================================
-- VUE 2 : Résultats ML
-- =====================================================

CREATE VIEW public.v_results AS
SELECT
    r.result_id,
    r.target_id,
    t.hostname,
    t.env,
    r.window_end,
    r.future_ts,
    r.model_version,
    r.kind,
    r.metric,
    r.method,
    r.unit,
    r.quality,
    r.score,
    r.value,
    r.threshold,
    r.eta_s,
    r.horizon_s,
    r.is_anomaly,
    r.breach_predicted,
    r.created_at

FROM public.analysis_results AS r
JOIN public.targets AS t
    ON t.target_id = r.target_id;


-- =====================================================
-- VUE 3 : Incidents
-- =====================================================

CREATE VIEW public.v_incidents AS
SELECT
    i.incident_id,
    i.target_id,
    t.hostname,
    t.env,
    i.type,
    i.severity,
    i.status,
    i.reason,
    i.opened_at,
    i.updated_at,
    i.resolved_at,
    i.result_id,
    i.normal_streak,
    i.reopen_count,
    i.flapping

FROM public.incidents AS i
JOIN public.targets AS t
    ON t.target_id = i.target_id;


-- =====================================================
-- Permissions
-- =====================================================

REVOKE ALL ON
    public.v_target_health,
    public.v_results,
    public.v_incidents
FROM PUBLIC;

GRANT SELECT ON
    public.v_target_health,
    public.v_results,
    public.v_incidents
TO aiops_api, aiops_grafana;

COMMIT;
