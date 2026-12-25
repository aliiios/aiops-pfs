-- 005 : besoins du worker d'incidents (M4)
-- BROUILLON propose par M4 (review PR #43) -- a valider / adapter par M2.
--   1. incidents.last_normal_at : reprise apres redemarrage (fenetres normales consecutives)
--   2. incident_events         : historique des transitions (RCA)
--   3. curseur du worker        : aiops_api peut lire/ecrire cursors
--   4. index analysis_results(window_end) : "tous les resultats d'une fenetre"

BEGIN;

SET LOCAL ROLE aiops_migrate;

-- 1. Derniere fenetre normale (NULL si aucune)

ALTER TABLE public.incidents
    ADD COLUMN last_normal_at TIMESTAMPTZ;

ALTER TABLE public.incidents
    ADD CONSTRAINT chk_last_normal_at
        CHECK (last_normal_at IS NULL OR last_normal_at <= updated_at);


-- 2. Historique des transitions

CREATE TABLE public.incident_events (
    event_id BIGSERIAL PRIMARY KEY,

    incident_id UUID NOT NULL
        REFERENCES public.incidents(incident_id),

    ts TIMESTAMPTZ NOT NULL
        CHECK (ts = date_trunc('minute', ts, 'UTC')),

    event TEXT NOT NULL
        CHECK (event IN (
            'opened', 'updated', 'went_unknown',
            'resolved', 'reopened', 'new_episode'
        )),

    from_status TEXT NOT NULL
        CHECK (from_status IN ('none', 'open', 'unknown', 'resolved')),

    to_status TEXT NOT NULL
        CHECK (to_status IN ('open', 'unknown', 'resolved')),

    reason TEXT,

    result_id UUID
        REFERENCES public.analysis_results(result_id),

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_incident_events_incident_ts
    ON public.incident_events(incident_id, ts);


-- 4. Lecture "tous les resultats d'une fenetre"

CREATE INDEX idx_analysis_results_window_end
    ON public.analysis_results(window_end);


-- Vue lecture seule pour Grafana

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


-- Permissions

REVOKE ALL ON public.incident_events, public.v_incident_events FROM PUBLIC;

GRANT SELECT, INSERT ON public.incident_events TO aiops_api;
GRANT USAGE ON SEQUENCE public.incident_events_event_id_seq TO aiops_api;

-- 3. Curseur du worker (ligne source = 'incident_worker')
GRANT SELECT, INSERT, UPDATE ON public.cursors TO aiops_api;

GRANT SELECT ON public.v_incident_events TO aiops_api, aiops_grafana;

COMMIT;
