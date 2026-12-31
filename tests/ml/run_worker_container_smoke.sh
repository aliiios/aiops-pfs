#!/usr/bin/env bash

set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

SUFFIX="$(date +%s)-$$"
IMAGE="aiops-ml-smoke:$SUFFIX"
NETWORK=""
PG=""
WORKER=""
BUILD_CONTEXT="$(mktemp -d)"

cleanup() {
    if [[ -n "$WORKER" ]]; then
        docker rm -f -v "$WORKER" >/dev/null 2>&1 || true
    fi

    if [[ -n "$PG" ]]; then
        docker rm -f -v "$PG" >/dev/null 2>&1 || true
    fi

    if [[ -n "$NETWORK" ]]; then
        docker network rm "$NETWORK" >/dev/null 2>&1 || true
    fi

    docker image rm "$IMAGE" >/dev/null 2>&1 || true
    rm -rf -- "$BUILD_CONTEXT"
}

trap cleanup EXIT

UV_VERSION="$(uv --version | awk '{print $2}')"

# Reproduce a build from a restricted private checkout.
cp -R ml/Dockerfile ml/.dockerignore ml/pyproject.toml \
    ml/uv.lock ml/src ml/configs "$BUILD_CONTEXT/"

find "$BUILD_CONTEXT/src" "$BUILD_CONTEXT/configs" \
    -type d -exec chmod 0700 {} +

find "$BUILD_CONTEXT/src" "$BUILD_CONTEXT/configs" \
    -type f -exec chmod 0600 {} +

docker build \
    --build-arg UV_VERSION="$UV_VERSION" \
    -t "$IMAGE" \
    "$BUILD_CONTEXT"

echo "Testing non-root CLI from restricted build context"

docker run --rm \
    --network none \
    --read-only \
    --cap-drop ALL \
    --security-opt no-new-privileges \
    "$IMAGE" --help

NETWORK="$(docker network create "aiops-ml-smoke-$SUFFIX")"

export POSTGRES_PASSWORD
POSTGRES_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"

ML_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"

PG="$(docker run -d \
    --network "$NETWORK" \
    --network-alias postgres \
    --env POSTGRES_PASSWORD \
    --env POSTGRES_USER=aiops_admin \
    --env POSTGRES_DB=aiops \
    postgres:17)"

ready=0

for _ in $(seq 1 60); do
    if docker exec "$PG" pg_isready \
        -h 127.0.0.1 \
        -U aiops_admin -d aiops >/dev/null 2>&1; then
        ready=1
        break
    fi

    sleep 1
done

test "$ready" = "1"

db() {
    docker exec -i "$PG" \
        psql -U aiops_admin -d aiops \
        -v ON_ERROR_STOP=1 "$@"
}

for migration in data/migrations/*.sql; do
    db < "$migration"
done

db < data/catalog/seed_targets.sql

printf "CREATE ROLE aiops_ml_test LOGIN PASSWORD '%s' IN ROLE aiops_ml;\n" \
    "$ML_PASSWORD" | db

WINDOW_END="$(python3 -c '
from datetime import UTC, datetime, timedelta
now = datetime.now(UTC) - timedelta(minutes=2)
print(now.replace(second=0, microsecond=0).isoformat())
')"

HOST_FIXTURE="$(cat contracts/fixtures/sql/feature_host.json)"
APP_FIXTURE="$(cat contracts/fixtures/sql/feature_lab_api.json)"

db \
    -v host_fixture="$HOST_FIXTURE" \
    -v app_fixture="$APP_FIXTURE" \
    -v window_end="$WINDOW_END" <<'SQL'
BEGIN;

SET LOCAL ROLE aiops_ingest;

INSERT INTO public.features
SELECT (
    jsonb_populate_record(
        NULL::public.features,
        :'host_fixture'::jsonb ||
        jsonb_build_object(
            'window_end',
            :'window_end'::timestamptz
                - g.offset_min * INTERVAL '1 minute',
            'ingested_at',
            :'window_end'::timestamptz
                - g.offset_min * INTERVAL '1 minute'
                + INTERVAL '20 seconds'
        )
    )
).*
FROM generate_series(0, 5) AS g(offset_min);

INSERT INTO public.features
SELECT *
FROM jsonb_populate_record(
    NULL::public.features,
    :'app_fixture'::jsonb ||
    jsonb_build_object(
        'window_end', :'window_end'::timestamptz,
        'ingested_at', :'window_end'::timestamptz
            + INTERVAL '20 seconds'
    )
);

UPDATE public.targets
SET enabled = FALSE
WHERE target_id = 's1.host';

COMMIT;
SQL

export AIOPS_ML_DSN="postgresql://aiops_ml_test:${ML_PASSWORD}@postgres:5432/aiops"

unset POSTGRES_PASSWORD ML_PASSWORD

echo "Testing packaged worker"

docker run --rm \
    --network "$NETWORK" \
    --env AIOPS_ML_DSN \
    "$IMAGE" \
    --provisional \
    --window-end "$WINDOW_END"

echo "Testing idempotent replay"

OUTPUT="$(docker run --rm \
    --network "$NETWORK" \
    --env AIOPS_ML_DSN \
    "$IMAGE" \
    --provisional \
    --window-end "$WINDOW_END" 2>&1)"

printf '%s\n' "$OUTPUT"

grep -q 'written=0' <<< "$OUTPUT"

COUNTS="$(db -At -c "
    SELECT
        COUNT(*),
        COUNT(*) FILTER (WHERE quality = 'valid'),
        COUNT(*) FILTER (
            WHERE quality <> 'valid'
            AND is_anomaly IS NULL
            AND breach_predicted IS NULL
        )
    FROM public.analysis_results;
")"

test "$COUNTS" = "9|5|4"

echo "PASS: Container generated 9 results"
echo "PASS: 5 valid and 4 unknown results"
echo "PASS: Replay did not duplicate results"

echo "Testing continuous worker and metrics endpoint"

WORKER="$(docker run -d \
    --network "$NETWORK" \
    --publish 127.0.0.1::9108 \
    --env AIOPS_ML_DSN \
    "$IMAGE" \
    --provisional \
    --replay-minutes 1 \
    --metrics-host 0.0.0.0)"

PORT_BINDING="$(docker port "$WORKER" 9108/tcp)"

[[ "$PORT_BINDING" =~ ^127\.0\.0\.1:([0-9]+)$ ]]

PORT="${BASH_REMATCH[1]}"

ready=0

for _ in $(seq 1 60); do
    if METRICS="$(curl -fsS --max-time 2 \
        "http://127.0.0.1:$PORT/metrics" 2>/dev/null)"; then

        if awk '
            $1 == "aiops_ml_windows_processed_total" && $2 + 0 >= 1 {
                found = 1
            }
            END {exit !found}
        ' <<< "$METRICS"; then
            ready=1
            break
        fi
    fi

    sleep 1
done

if [[ "$ready" != "1" ]]; then
    docker logs "$WORKER"
    exit 1
fi

printf '%s\n' "$METRICS"

grep -q '^aiops_ml_freshness_seconds ' <<< "$METRICS"

echo "PASS: Prometheus metrics exposed"

docker stop --time 15 "$WORKER" >/dev/null

EXIT_CODE="$(docker inspect \
    --format '{{.State.ExitCode}}' "$WORKER")"

test "$EXIT_CODE" = "0"

echo "PASS: Graceful shutdown"
echo "ALL ML CONTAINER SMOKE TESTS PASSED"
