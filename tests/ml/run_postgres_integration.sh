#!/usr/bin/env bash

set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

export POSTGRES_PASSWORD
POSTGRES_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"

ML_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"

CONTAINER="$(docker run --rm -d \
    --publish 127.0.0.1::5432 \
    --env POSTGRES_PASSWORD \
    --env POSTGRES_DB=aiops \
    --env POSTGRES_USER=aiops_admin \
    postgres:17)"

cleanup() {
    docker rm -f -v "$CONTAINER" >/dev/null 2>&1 || true
}

trap cleanup EXIT

echo "Waiting for isolated PostgreSQL instance"

ready=0

for _ in $(seq 1 60); do
    if docker exec "$CONTAINER" \
        pg_isready -h 127.0.0.1 \
        -U aiops_admin -d aiops >/dev/null 2>&1; then
        ready=1
        break
    fi

    sleep 1
done

if [[ "$ready" != "1" ]]; then
    echo "PostgreSQL startup failed"
    exit 1
fi

db() {
    docker exec -i "$CONTAINER" \
        psql -U aiops_admin -d aiops \
        -v ON_ERROR_STOP=1 "$@"
}

for migration in data/migrations/*.sql; do
    echo "Applying $migration"
    db < "$migration"
done

db < data/catalog/seed_targets.sql

printf "CREATE ROLE aiops_ml_test LOGIN PASSWORD '%s' IN ROLE aiops_ml;\n" \
    "$ML_PASSWORD" | db

HOST_FIXTURE="$(cat contracts/fixtures/sql/feature_host.json)"
APP_FIXTURE="$(cat contracts/fixtures/sql/feature_lab_api.json)"

db \
    -v host_fixture="$HOST_FIXTURE" \
    -v app_fixture="$APP_FIXTURE" <<'SQL'
BEGIN;

SET LOCAL ROLE aiops_ingest;

INSERT INTO public.features
SELECT (
    jsonb_populate_record(
        NULL::public.features,
        :'host_fixture'::jsonb ||
        jsonb_build_object(
            'window_end',
            (:'host_fixture'::jsonb ->> 'window_end')::timestamptz
                - g.minutes_ago * INTERVAL '1 minute',
            'ingested_at',
            (:'host_fixture'::jsonb ->> 'ingested_at')::timestamptz
                - g.minutes_ago * INTERVAL '1 minute'
        )
    )
).*
FROM generate_series(-1, 6) AS g(minutes_ago);

INSERT INTO public.features
SELECT *
FROM jsonb_populate_record(
    NULL::public.features,
    :'app_fixture'::jsonb
);

INSERT INTO public.features
SELECT *
FROM jsonb_populate_record(
    NULL::public.features,
    :'host_fixture'::jsonb ||
    jsonb_build_object('target_id', 's1.host')
);

UPDATE public.targets
SET enabled = FALSE
WHERE target_id = 's1.host';

COMMIT;
SQL

PORT_BINDING="$(docker port "$CONTAINER" 5432/tcp)"

if [[ ! "$PORT_BINDING" =~ ^127\.0\.0\.1:([0-9]+)$ ]]; then
    echo "Unexpected PostgreSQL port binding"
    exit 1
fi

export AIOPS_ML_TEST_DB_PORT="${BASH_REMATCH[1]}"
export AIOPS_ML_TEST_DB_PASSWORD="$ML_PASSWORD"
export AIOPS_RUN_POSTGRES_TESTS=1

unset POSTGRES_PASSWORD

echo "Running ML tests against isolated PostgreSQL"

uv run --project ml --locked python -m pytest tests/ml -q

echo "ALL ML POSTGRESQL INTEGRATION TESTS PASSED"
