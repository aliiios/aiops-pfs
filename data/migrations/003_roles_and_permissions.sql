
BEGIN;

-- 1. Application privilege roles
-- Login accounts will be provisioned separately.

CREATE ROLE aiops_migrate NOLOGIN;
CREATE ROLE aiops_ingest NOLOGIN;
CREATE ROLE aiops_ml NOLOGIN;
CREATE ROLE aiops_api NOLOGIN;
CREATE ROLE aiops_grafana NOLOGIN;


-- 2. Restrict public access

REVOKE CONNECT, TEMPORARY ON DATABASE aiops FROM PUBLIC;

REVOKE CREATE ON SCHEMA public FROM PUBLIC;

REVOKE ALL PRIVILEGES ON
    public.targets,
    public.features,
    public.cursors,
    public.experiment_runs,
    public.analysis_results,
    public.incidents,
    public.notifications
FROM PUBLIC;


-- 3. Database and schema access

GRANT CONNECT ON DATABASE aiops TO
    aiops_migrate,
    aiops_ingest,
    aiops_ml,
    aiops_api,
    aiops_grafana;

GRANT USAGE ON SCHEMA public TO
    aiops_migrate,
    aiops_ingest,
    aiops_ml,
    aiops_api,
    aiops_grafana;


-- 4. Migration role

GRANT CREATE ON SCHEMA public TO aiops_migrate;

ALTER TABLE public.targets
    OWNER TO aiops_migrate;

ALTER TABLE public.features
    OWNER TO aiops_migrate;

ALTER TABLE public.cursors
    OWNER TO aiops_migrate;

ALTER TABLE public.experiment_runs
    OWNER TO aiops_migrate;

ALTER TABLE public.analysis_results
    OWNER TO aiops_migrate;

ALTER TABLE public.incidents
    OWNER TO aiops_migrate;

ALTER TABLE public.notifications
    OWNER TO aiops_migrate;


-- 5. M2: ETL and data ingestion

GRANT SELECT, INSERT, UPDATE ON
    public.targets,
    public.features,
    public.experiment_runs,
    public.cursors
TO aiops_ingest;


-- 6. M3: Machine Learning

GRANT SELECT ON
    public.targets,
    public.features,
    public.experiment_runs
TO aiops_ml;

GRANT SELECT, INSERT, UPDATE ON
    public.analysis_results
TO aiops_ml;


-- 7. M4: API and incident management

GRANT SELECT ON
    public.targets,
    public.features,
    public.analysis_results
TO aiops_api;

GRANT SELECT, INSERT, UPDATE ON
    public.incidents
TO aiops_api;

GRANT SELECT, INSERT ON
    public.notifications
TO aiops_api;


-- 8. Grafana
-- SELECT privileges on views will be granted
-- in the next migration.

COMMIT;
