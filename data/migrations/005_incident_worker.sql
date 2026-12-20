
BEGIN;

SET LOCAL ROLE aiops_migrate;

SET LOCAL lock_timeout = '5s';


-- 1. Track consecutive normal windows.

ALTER TABLE public.incidents
    ADD COLUMN last_normal_at TIMESTAMPTZ;

ALTER TABLE public.incidents
    ADD CONSTRAINT chk_last_normal_at
        CHECK (
            last_normal_at IS NULL
            OR last_normal_at <= updated_at
        );


-- 2. Incident transition history.

CREATE TABLE public.incident_events (

    event_id BIGSERIAL PRIMARY KEY,

    incident_id UUID NOT NULL
        REFERENCES public.incidents(incident_id),

    ts TIMESTAMPTZ NOT NULL
        CHECK (
            ts = date_trunc('minute', ts, 'UTC')
        ),

    event TEXT NOT NULL
        CHECK (event IN (
            'opened',
            'updated',
            'went_unknown',
            'resolved',
            'reopened',
            'new_episode'
        )),

    from_status TEXT NOT NULL
        CHECK (from_status IN (
            'none',
            'open',
            'unknown',
            'resolved'
        )),

    to_status TEXT NOT NULL
        CHECK (to_status IN (
            'open',
            'unknown',
            'resolved'
        )),

    reason TEXT,

    result_id UUID
        REFERENCES public.analysis_results(result_id),

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);


CREATE INDEX idx_incident_events_incident_ts
    ON public.incident_events(incident_id, ts);


-- 3. Optimize ML result lookup by window.

CREATE INDEX idx_analysis_results_window_end
    ON public.analysis_results(window_end);


-- 4. Read-only view for API and Grafana.

CREATE VIEW public.v_incident_events AS
SELECT
    e.event_id,
    e.incident_id,
    i.target_id,
    i.type,
    e.ts,
    e.event,
    e.from_status,
    e.to_status,
    e.reason,
    e.result_id
FROM public.incident_events AS e
JOIN public.incidents AS i
    ON i.incident_id = e.incident_id;


-- 5. Least-privilege permissions.

REVOKE ALL ON
    public.incident_events,
    public.v_incident_events
FROM PUBLIC;

REVOKE ALL ON SEQUENCE
    public.incident_events_event_id_seq
FROM PUBLIC;

GRANT SELECT, INSERT
    ON public.incident_events
TO aiops_api;

GRANT USAGE
    ON SEQUENCE public.incident_events_event_id_seq
TO aiops_api;

GRANT SELECT
    ON public.v_incident_events
TO aiops_api, aiops_grafana;


-- 6. Isolate the incident worker checkpoint.

ALTER TABLE public.cursors
    ENABLE ROW LEVEL SECURITY;

-- Preserve existing M2 ingestion permissions.

CREATE POLICY cursors_ingest_policy
    ON public.cursors
    FOR ALL
    TO aiops_ingest
    USING (TRUE)
    WITH CHECK (TRUE);

-- M4 can only read and write its own checkpoint.

CREATE POLICY cursors_incident_worker_policy
    ON public.cursors
    FOR ALL
    TO aiops_api
    USING (source = 'incident_worker')
    WITH CHECK (source = 'incident_worker');

GRANT SELECT, INSERT, UPDATE
    ON public.cursors
TO aiops_api;


COMMIT;
