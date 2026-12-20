
BEGIN;

-- 1. Ground truth and experimental runs

CREATE TABLE experiment_runs (
    run_id UUID PRIMARY KEY,
    target_id TEXT NOT NULL
        REFERENCES targets(target_id),
    scenario TEXT NOT NULL,
    start_utc TIMESTAMPTZ,
    end_utc TIMESTAMPTZ,
    expected_symptoms JSONB NOT NULL DEFAULT '[]'::JSONB,
    status TEXT NOT NULL
        CHECK (status IN ('planned', 'running', 'done', 'aborted')),
    config_hash TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CHECK (
        end_utc IS NULL
        OR (start_utc IS NOT NULL AND end_utc > start_utc)
    ),

    CHECK (status <> 'running' OR start_utc IS NOT NULL),

    CHECK (
        status <> 'done'
        OR (start_utc IS NOT NULL AND end_utc IS NOT NULL)
    )
);

CREATE INDEX idx_experiment_runs_target_time
    ON experiment_runs(target_id, start_utc);


-- 2. Machine Learning output contract v1

CREATE TABLE analysis_results (
    result_id UUID PRIMARY KEY,

    target_id TEXT NOT NULL
        REFERENCES targets(target_id),

    window_end TIMESTAMPTZ NOT NULL
        CHECK (
            window_end = date_trunc('minute', window_end, 'UTC')
        ),

    future_ts TIMESTAMPTZ NOT NULL,

    model_version TEXT NOT NULL,

    kind TEXT NOT NULL
        CHECK (kind IN ('anomaly', 'forecast')),

    metric TEXT NOT NULL,
    method TEXT NOT NULL,
    unit TEXT NOT NULL,

    quality TEXT NOT NULL
        CHECK (quality IN ('valid', 'partial', 'missing')),

    score DOUBLE PRECISION
        CHECK (score > '-Infinity' AND score < 'Infinity'),

    value DOUBLE PRECISION
        CHECK (value > '-Infinity' AND value < 'Infinity'),

    threshold DOUBLE PRECISION
        CHECK (threshold > '-Infinity' AND threshold < 'Infinity'),

    eta_s DOUBLE PRECISION
        CHECK (eta_s >= 0 AND eta_s < 'Infinity'),

    horizon_s INTEGER NOT NULL
        CHECK (horizon_s IN (0, 300)),

    is_anomaly BOOLEAN,
    breach_predicted BOOLEAN,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    UNIQUE (
        target_id, window_end, model_version,
        kind, metric, method, horizon_s
    ),

    CONSTRAINT chk_future_timestamp
        CHECK (
            future_ts =
                window_end + horizon_s * INTERVAL '1 second'
        ),

    CONSTRAINT chk_result_kind
        CHECK (
            (
                kind = 'anomaly'
                AND horizon_s = 0
                AND value IS NULL
                AND eta_s IS NULL
                AND breach_predicted IS NULL
            )
            OR
            (
                kind = 'forecast'
                AND horizon_s = 300
                AND metric = 'disk_pct'
                AND unit = 'pct'
                AND score IS NULL
                AND is_anomaly IS NULL
            )
        ),

    CONSTRAINT chk_forecast_range
        CHECK (
            kind <> 'forecast'
            OR (
                (value IS NULL OR value BETWEEN 0 AND 100)
                AND
                (threshold IS NULL OR threshold BETWEEN 0 AND 100)
            )
        ),

    CONSTRAINT chk_valid_result
        CHECK (
            quality <> 'valid'
            OR (
                threshold IS NOT NULL
                AND (
                    (
                        kind = 'anomaly'
                        AND score IS NOT NULL
                        AND is_anomaly IS NOT NULL
                    )
                    OR
                    (
                        kind = 'forecast'
                        AND value IS NOT NULL
                        AND breach_predicted IS NOT NULL
                    )
                )
            )
        ),

    CONSTRAINT chk_incomplete_result
        CHECK (
            quality = 'valid'
            OR (
                score IS NULL
                AND value IS NULL
                AND eta_s IS NULL
                AND is_anomaly IS NULL
                AND breach_predicted IS NULL
            )
        ),

    CONSTRAINT chk_ml_decision_consistency
        CHECK (
            quality <> 'valid'
            OR (
                kind = 'anomaly'
                AND is_anomaly = (score >= threshold)
            )
            OR (
                kind = 'forecast'
                AND breach_predicted = (value >= threshold)
            )
        )
);


-- 3. Incident lifecycle

CREATE TABLE incidents (
    incident_id UUID PRIMARY KEY,

    target_id TEXT NOT NULL
        REFERENCES targets(target_id),

    type TEXT NOT NULL,

    severity TEXT NOT NULL
        CHECK (severity IN ('warning', 'critical')),

    status TEXT NOT NULL
        CHECK (status IN ('open', 'unknown', 'resolved')),

    reason TEXT NOT NULL,

    opened_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    resolved_at TIMESTAMPTZ,

    result_id UUID
        REFERENCES analysis_results(result_id),

    normal_streak INTEGER NOT NULL DEFAULT 0
        CHECK (normal_streak >= 0),

    reopen_count INTEGER NOT NULL DEFAULT 0
        CHECK (reopen_count >= 0),

    flapping BOOLEAN NOT NULL DEFAULT FALSE,

    CHECK (updated_at >= opened_at),

    CHECK (
        (
            status = 'resolved'
            AND resolved_at IS NOT NULL
            AND resolved_at >= opened_at
            AND resolved_at <= updated_at
        )
        OR
        (
            status IN ('open', 'unknown')
            AND resolved_at IS NULL
        )
    )
);

CREATE UNIQUE INDEX idx_one_active_incident
    ON incidents(target_id, type)
    WHERE status IN ('open', 'unknown');

CREATE INDEX idx_incidents_status_updated
    ON incidents(status, updated_at DESC);


-- 4. Alertmanager notification receipts

CREATE TABLE notifications (
    receipt_key TEXT PRIMARY KEY,

    incident_id UUID
        REFERENCES incidents(incident_id),

    alert_key TEXT NOT NULL,

    status TEXT NOT NULL
        CHECK (status IN ('firing', 'resolved')),

    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    payload JSONB NOT NULL
        CHECK (jsonb_typeof(payload) = 'object')
);

CREATE INDEX idx_notifications_incident
    ON notifications(incident_id);

COMMIT;
