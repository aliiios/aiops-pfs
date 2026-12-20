
BEGIN;

-- 1. Catalogue des cibles supervisées

CREATE TABLE targets (
    target_id TEXT PRIMARY KEY,
    host_id TEXT NOT NULL,
    hostname TEXT NOT NULL,
    service_id TEXT,
    kind TEXT NOT NULL
        CHECK (kind IN ('host', 'container', 'service')),
    env TEXT NOT NULL,

    metric_profile JSONB NOT NULL
        CHECK (jsonb_typeof(metric_profile) = 'object'),

    enabled BOOLEAN NOT NULL DEFAULT TRUE,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);


-- 2. Métriques agrégées par fenêtre de 60 secondes

CREATE TABLE features (
    target_id TEXT NOT NULL
        REFERENCES targets(target_id),

    window_end TIMESTAMPTZ NOT NULL
        CHECK (
            window_end = date_trunc('minute', window_end, 'UTC')
        ),

    cpu_pct DOUBLE PRECISION
        CHECK (cpu_pct BETWEEN 0 AND 100),

    ram_pct DOUBLE PRECISION
        CHECK (ram_pct BETWEEN 0 AND 100),

    disk_pct DOUBLE PRECISION
        CHECK (disk_pct BETWEEN 0 AND 100),

    "net_rx_Bps" DOUBLE PRECISION
        CHECK ("net_rx_Bps" >= 0 AND "net_rx_Bps" < 'Infinity'),

    "net_tx_Bps" DOUBLE PRECISION
        CHECK ("net_tx_Bps" >= 0 AND "net_tx_Bps" < 'Infinity'),

    net_err_ps DOUBLE PRECISION
        CHECK (net_err_ps >= 0 AND net_err_ps < 'Infinity'),

    uptime_s DOUBLE PRECISION
        CHECK (uptime_s >= 0 AND uptime_s < 'Infinity'),

    latency_ms DOUBLE PRECISION
        CHECK (latency_ms >= 0 AND latency_ms < 'Infinity'),

    err_pct DOUBLE PRECISION
        CHECK (err_pct BETWEEN 0 AND 100),

    availability SMALLINT
        CHECK (availability IN (0, 1)),

    counts JSONB NOT NULL DEFAULT '{}'::JSONB
        CHECK (jsonb_typeof(counts) = 'object'),

    quality TEXT NOT NULL
        CHECK (quality IN ('valid', 'partial', 'missing')),

    schema_version INTEGER NOT NULL DEFAULT 1
        CHECK (schema_version >= 1),

    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    PRIMARY KEY (target_id, window_end)
);


-- Index pour les recherches sur une période temporelle

CREATE INDEX idx_features_window_end
    ON features(window_end);


-- 3. Checkpoint de l'ETL

CREATE TABLE cursors (
    source TEXT PRIMARY KEY,
    committed_until TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

COMMIT;
