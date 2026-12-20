
BEGIN;

SET LOCAL TIME ZONE 'UTC';


-- 1. Verify that M2 keeps its checkpoint access.

SET LOCAL ROLE aiops_ingest;

INSERT INTO public.cursors (
    source,
    committed_until
)
VALUES (
    'prometheus',
    '2026-12-20 10:00:00+00'
)
ON CONFLICT (source) DO NOTHING;


DO $$
BEGIN

    IF NOT EXISTS (
        SELECT 1
        FROM public.cursors
        WHERE source = 'prometheus'
    ) THEN
        RAISE EXCEPTION 'ETL cursor unavailable';
    END IF;

    RAISE NOTICE 'PASS: ETL cursor remains accessible';

END;
$$;


-- 2. Verify M4 checkpoint isolation.

SET LOCAL ROLE aiops_api;


DO $$
DECLARE
    affected INTEGER;
BEGIN

    IF EXISTS (
        SELECT 1
        FROM public.cursors
        WHERE source = 'prometheus'
    ) THEN
        RAISE EXCEPTION 'API can read ETL cursor';
    END IF;

    RAISE NOTICE 'PASS: API cannot read ETL cursor';

    UPDATE public.cursors
    SET committed_until = '2026-12-20 11:00:00+00'
    WHERE source = 'prometheus';

    GET DIAGNOSTICS affected = ROW_COUNT;

    IF affected <> 0 THEN
        RAISE EXCEPTION 'API modified ETL cursor';
    END IF;

    RAISE NOTICE 'PASS: API cannot update ETL cursor';

    BEGIN

        INSERT INTO public.cursors (
            source,
            committed_until
        )
        VALUES (
            'unauthorized_source',
            '2026-12-20 10:00:00+00'
        );

        RAISE EXCEPTION 'Unauthorized cursor accepted';

    EXCEPTION
        WHEN insufficient_privilege THEN
            RAISE NOTICE
                'PASS: Unauthorized cursor rejected';
    END;

END;
$$;


-- 3. Verify M4 checkpoint upsert.

INSERT INTO public.cursors (
    source,
    committed_until
)
VALUES (
    'incident_worker',
    '2026-12-20 10:00:00+00'
)
ON CONFLICT (source)
DO UPDATE SET
    committed_until = EXCLUDED.committed_until,
    updated_at = NOW();


INSERT INTO public.cursors (
    source,
    committed_until
)
VALUES (
    'incident_worker',
    '2026-12-20 10:01:00+00'
)
ON CONFLICT (source)
DO UPDATE SET
    committed_until = EXCLUDED.committed_until,
    updated_at = NOW();


DO $$
BEGIN

    IF NOT EXISTS (
        SELECT 1
        FROM public.cursors
        WHERE source = 'incident_worker'
          AND committed_until =
              '2026-12-20 10:01:00+00'
    ) THEN
        RAISE EXCEPTION 'Incident checkpoint failed';
    END IF;

    RAISE NOTICE 'PASS: M4 checkpoint upsert';

END;
$$;


-- 4. Create a synthetic incident.

INSERT INTO public.incidents (
    incident_id,
    target_id,
    type,
    severity,
    status,
    reason,
    opened_at,
    updated_at,
    normal_streak,
    last_normal_at
)
VALUES (
    '00000000-0000-0000-0000-000000000005',
    's3.lab-api',
    'test_migration_005',
    'warning',
    'open',
    'Synthetic integration test',
    '2026-12-20 10:00:00+00',
    '2026-12-20 10:01:00+00',
    1,
    '2026-12-20 10:01:00+00'
);


-- 5. Insert an incident transition as the API role.

INSERT INTO public.incident_events (
    incident_id,
    ts,
    event,
    from_status,
    to_status,
    reason
)
VALUES (
    '00000000-0000-0000-0000-000000000005',
    '2026-12-20 10:00:00+00',
    'opened',
    'none',
    'open',
    'Synthetic event'
);


DO $$
BEGIN

    IF NOT EXISTS (
        SELECT 1
        FROM public.incident_events
        WHERE incident_id =
            '00000000-0000-0000-0000-000000000005'
    ) THEN
        RAISE EXCEPTION 'Incident event not stored';
    END IF;

    RAISE NOTICE 'PASS: API incident event insertion';

END;
$$;


-- 6. Verify Grafana read-only access.

SET LOCAL ROLE aiops_grafana;


DO $$
BEGIN

    IF NOT EXISTS (
        SELECT 1
        FROM public.v_incident_events
        WHERE incident_id =
            '00000000-0000-0000-0000-000000000005'
    ) THEN
        RAISE EXCEPTION 'Grafana view unavailable';
    END IF;

    IF has_table_privilege(
        current_user,
        'public.incident_events',
        'INSERT'
    ) THEN
        RAISE EXCEPTION 'Grafana can write events';
    END IF;

    RAISE NOTICE 'PASS: Grafana read-only access';

END;
$$;


RESET ROLE;

ROLLBACK;
