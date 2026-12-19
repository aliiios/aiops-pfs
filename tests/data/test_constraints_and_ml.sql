\set ON_ERROR_STOP on

BEGIN;

SET LOCAL TIME ZONE 'UTC';

-- =====================================================
-- 1. Test feature constraints
-- =====================================================

SET LOCAL ROLE aiops_ingest;

INSERT INTO public.features
SELECT *
FROM jsonb_populate_record(
    NULL::public.features,
    :'host_fixture'::jsonb
);

DO $$
BEGIN

    -- CPU percentage must not exceed 100.

    BEGIN
        UPDATE public.features
        SET cpu_pct = 150
        WHERE target_id = 's3.host'
          AND window_end = '2026-12-19T18:00:00Z';

        RAISE EXCEPTION 'FAIL: Invalid CPU accepted';

    EXCEPTION
        WHEN check_violation THEN
            RAISE NOTICE 'PASS: Invalid CPU rejected';
    END;

    -- Duplicate feature windows must be rejected.

    BEGIN
        INSERT INTO public.features
        SELECT *
        FROM public.features
        WHERE target_id = 's3.host'
          AND window_end = '2026-12-19T18:00:00Z';

        RAISE EXCEPTION 'FAIL: Duplicate feature accepted';

    EXCEPTION
        WHEN unique_violation THEN
            RAISE NOTICE 'PASS: Duplicate feature rejected';
    END;

    -- Windows must be aligned to one minute.

    BEGIN
        UPDATE public.features
        SET window_end = window_end + INTERVAL '1 second'
        WHERE target_id = 's3.host'
          AND window_end = '2026-12-19T18:00:00Z';

        RAISE EXCEPTION 'FAIL: Unaligned window accepted';

    EXCEPTION
        WHEN check_violation THEN
            RAISE NOTICE 'PASS: Unaligned window rejected';
    END;

END $$;


-- =====================================================
-- 2. Insert M3 ML result fixtures
-- =====================================================

SET LOCAL ROLE aiops_ml;

INSERT INTO public.analysis_results (
    result_id,
    target_id,
    window_end,
    future_ts,
    model_version,
    kind,
    metric,
    method,
    unit,
    quality,
    score,
    value,
    threshold,
    eta_s,
    horizon_s,
    is_anomaly,
    breach_predicted
)
SELECT
    result_id,
    target_id,
    window_end,
    future_ts,
    model_version,
    kind,
    metric,
    method,
    unit,
    quality,
    score,
    value,
    threshold,
    eta_s,
    horizon_s,
    is_anomaly,
    breach_predicted
FROM jsonb_populate_recordset(
    NULL::public.analysis_results,
    jsonb_build_array(
        :'anomaly_valid'::jsonb,
        :'anomaly_partial'::jsonb,
        :'forecast_valid'::jsonb
            || '{"target_id":"s3.host"}'::jsonb,
        :'forecast_missing'::jsonb
            || '{"target_id":"s3.host"}'::jsonb
    )
);


-- =====================================================
-- 3. Test ML result constraints
-- =====================================================

DO $$
BEGIN

    -- Partial results must not contain a binary decision.

    BEGIN
        UPDATE public.analysis_results
        SET is_anomaly = FALSE
        WHERE result_id =
            '00000000-0000-4000-8000-000000000003';

        RAISE EXCEPTION 'FAIL: Partial anomaly decision accepted';

    EXCEPTION
        WHEN check_violation THEN
            RAISE NOTICE 'PASS: Partial anomaly decision rejected';
    END;

    -- Valid anomalies must have a non-NULL decision.

    BEGIN
        UPDATE public.analysis_results
        SET is_anomaly = NULL
        WHERE result_id =
            '00000000-0000-4000-8000-000000000001';

        RAISE EXCEPTION 'FAIL: NULL valid anomaly decision accepted';

    EXCEPTION
        WHEN check_violation THEN
            RAISE NOTICE 'PASS: NULL valid anomaly decision rejected';
    END;

    -- Forecast timestamps must match the horizon.

    BEGIN
        UPDATE public.analysis_results
        SET future_ts = window_end
        WHERE result_id =
            '00000000-0000-4000-8000-000000000002';

        RAISE EXCEPTION 'FAIL: Invalid forecast timestamp accepted';

    EXCEPTION
        WHEN check_violation THEN
            RAISE NOTICE 'PASS: Invalid forecast timestamp rejected';
    END;

    -- Results must reference a registered target.

    BEGIN
        UPDATE public.analysis_results
        SET target_id = 'unknown.target'
        WHERE result_id =
            '00000000-0000-4000-8000-000000000001';

        RAISE EXCEPTION 'FAIL: Unknown target accepted';

    EXCEPTION
        WHEN foreign_key_violation THEN
            RAISE NOTICE 'PASS: Unknown target rejected';
    END;

END $$;


-- =====================================================
-- 4. Verify Grafana can read ML results
-- =====================================================

SET LOCAL ROLE aiops_grafana;

SELECT
    target_id,
    kind,
    quality,
    is_anomaly,
    breach_predicted,
    horizon_s,
    window_end,
    future_ts
FROM public.v_results
ORDER BY kind, window_end;


-- =====================================================
-- 5. Remove all synthetic data
-- =====================================================

ROLLBACK;
