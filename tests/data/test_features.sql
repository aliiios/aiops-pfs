\set ON_ERROR_STOP on

BEGIN;

SET LOCAL TIME ZONE 'UTC';

SET LOCAL ROLE aiops_ingest;

-- Insert the synthetic host fixture.

INSERT INTO public.features
SELECT *
FROM jsonb_populate_record(
    NULL::public.features,
    :'host_fixture'::jsonb
);

-- Insert the synthetic application fixture.

INSERT INTO public.features
SELECT *
FROM jsonb_populate_record(
    NULL::public.features,
    :'app_fixture'::jsonb
);

-- Test the ML read permissions.

SET LOCAL ROLE aiops_ml;

SELECT
    target_id,
    window_end,
    cpu_pct,
    ram_pct,
    disk_pct,
    latency_ms,
    availability,
    quality
FROM public.features
ORDER BY target_id;

-- Test the Grafana views.

SET LOCAL ROLE aiops_grafana;

SELECT
    target_id,
    window_end,
    quality,
    freshness
FROM public.v_target_health
ORDER BY target_id;

SELECT COUNT(*) FROM public.v_results;

SELECT COUNT(*) FROM public.v_incidents;

-- Remove synthetic data after the test.

ROLLBACK;
