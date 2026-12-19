
BEGIN;

SET LOCAL ROLE aiops_ingest;

WITH profiles AS (
    SELECT
        'host' AS name,
        '{
            "name": "host",
            "required_metrics": [
                "cpu_pct", "ram_pct", "disk_pct",
                "net_rx_Bps", "net_tx_Bps",
                "net_err_ps", "uptime_s"
            ],
            "not_applicable": [
                "latency_ms", "err_pct", "availability"
            ]
        }'::jsonb AS profile

    UNION ALL

    SELECT
        'lab_api',
        '{
            "name": "lab_api",
            "required_metrics": [
                "cpu_pct", "ram_pct", "latency_ms",
                "err_pct", "availability"
            ],
            "not_applicable": [
                "disk_pct", "net_rx_Bps", "net_tx_Bps",
                "net_err_ps", "uptime_s"
            ]
        }'::jsonb
),
catalog (
    target_id, host_id, hostname, service_id,
    kind, env, profile_name, details
) AS (
    VALUES
        (
            's1.host', 's1', 'node0', NULL,
            'host', 'stable', 'host',
            '{"interface":"enp6s0f0","mountpoint":"/srv/aiops"}'::jsonb
        ),
        (
            's2.host', 's2', 'node1', NULL,
            'host', 'stable', 'host',
            '{"interface":"enp129s0f0","mountpoint":"/srv/aiops"}'::jsonb
        ),
        (
            's3.host', 's3', 'node2', NULL,
            'host', 'lab', 'host',
            '{"interface":"enp6s0f0","mountpoint":"/srv/aiops"}'::jsonb
        ),
        (
            's3.lab-api', 's3', 'node2', 'lab-api',
            'container', 'lab', 'lab_api',
            '{"port":8081}'::jsonb
        )
)
INSERT INTO public.targets (
    target_id,
    host_id,
    hostname,
    service_id,
    kind,
    env,
    metric_profile
)
SELECT
    c.target_id,
    c.host_id,
    c.hostname,
    c.service_id,
    c.kind,
    c.env,
    p.profile || c.details
FROM catalog AS c
JOIN profiles AS p
    ON p.name = c.profile_name
ON CONFLICT (target_id) DO NOTHING;

COMMIT;
