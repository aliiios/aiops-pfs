#!/usr/bin/env bash

set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

export SQL_FIXTURE_REF="${SQL_FIXTURE_REF:-origin/main}"
export ML_FIXTURE_REF="${ML_FIXTURE_REF:-origin/main}"

PROJECT="m2-schema-test-$(date +%s)-$$"
PG_TEST_PORT="${M2_TEST_PG_PORT:-15432}"

if [[ ! "$PG_TEST_PORT" =~ ^[0-9]{1,5}$ ]] \
    || (( PG_TEST_PORT < 1024 || PG_TEST_PORT > 65535 )); then
    echo "Invalid M2_TEST_PG_PORT: expected a TCP port from 1024 to 65535" >&2
    exit 2
fi

export M2_TEST_PG_PORT="$PG_TEST_PORT"

DC=(
    docker compose
    --env-file .env.m2.local
    -f data/compose.dev.yml
    -p "$PROJECT"
)

# Expose PostgreSQL locally only for ETL integration tests.
if [[ "${M2_RUN_PG_INTEGRATION:-0}" == "1" ]]; then
    DC+=(-f data/compose.etl.dev.yml)
fi

# Ensure that the temporary database uses isolated volumes.

"${DC[@]}" config --format json | python3 -c '
import json
import sys

config = json.load(sys.stdin)
project = sys.argv[1]

volumes = config.get("volumes", {})

if not volumes:
    sys.exit("FAIL: No isolated Docker volume found")

for volume in volumes.values():
    if volume.get("external"):
        sys.exit("FAIL: External volume detected")

    if not volume.get("name", "").startswith(project + "_"):
        sys.exit("FAIL: Volume is not isolated")

for service in config["services"].values():
    if service.get("container_name"):
        sys.exit("FAIL: Fixed container name detected")

    for mount in service.get("volumes", []):
        if mount.get("type") != "volume":
            sys.exit("FAIL: Non-isolated mount detected")

print("PASS: Temporary Docker volumes are isolated")
' "$PROJECT"


# Fixtures from Git.

HOST_FIXTURE="$(git show "${SQL_FIXTURE_REF}:contracts/fixtures/sql/feature_host.json")"

APP_FIXTURE="$(git show "${SQL_FIXTURE_REF}:contracts/fixtures/sql/feature_lab_api.json")"

ANOMALY_VALID="$(git show "${ML_FIXTURE_REF}:contracts/fixtures/ml/anomaly_valid.json")"

ANOMALY_PARTIAL="$(git show "${ML_FIXTURE_REF}:contracts/fixtures/ml/anomaly_partial.json")"

FORECAST_VALID="$(git show "${ML_FIXTURE_REF}:contracts/fixtures/ml/forecast_valid.json")"

FORECAST_MISSING="$(git show "${ML_FIXTURE_REF}:contracts/fixtures/ml/forecast_missing.json")"


# Remove only the temporary environment when finished.

trap '"${DC[@]}" down -v' EXIT

echo "Starting temporary PostgreSQL: $PROJECT"

"${DC[@]}" up -d --wait --wait-timeout 60


# PostgreSQL helper.

db() {
    "${DC[@]}" exec -T postgres \
        psql -U aiops_admin -d aiops \
        -v ON_ERROR_STOP=1 "$@"
}


# Apply all migrations in order.

for migration in data/migrations/*.sql; do
    echo "Applying $migration"
    db < "$migration"
done


# Initialize the target catalog.

echo "Initializing target catalog"

db < data/catalog/seed_targets.sql

echo "Testing seed replay"

db < data/catalog/seed_targets.sql


# Test M2 feature fixtures.

echo "Testing feature fixtures"

db \
    -v host_fixture="$HOST_FIXTURE" \
    -v app_fixture="$APP_FIXTURE" \
    < tests/data/test_features.sql


# Test SQL constraints and M3 result fixtures.

echo "Testing constraints and ML results"

db \
    -v host_fixture="$HOST_FIXTURE" \
    -v anomaly_valid="$ANOMALY_VALID" \
    -v anomaly_partial="$ANOMALY_PARTIAL" \
    -v forecast_valid="$FORECAST_VALID" \
    -v forecast_missing="$FORECAST_MISSING" \
    < tests/data/test_constraints_and_ml.sql

# Test migration 005 and incident worker permissions.

echo "Testing migration 005"

db < tests/data/test_migration_005.sql


# Run optional ETL integration tests against the temporary database.
if [[ "${M2_RUN_PG_INTEGRATION:-0}" == "1" ]]; then
    echo "Preparing ETL integration test account"

    ETL_PASSWORD="$(openssl rand -hex 24)"

    if [[ "${GITHUB_ACTIONS:-}" == "true" ]]; then
        printf '::add-mask::%s\n' "$ETL_PASSWORD"
    fi

    db -v etl_password="$ETL_PASSWORD" <<'SQL'
CREATE ROLE aiops_ingest_ci
    WITH LOGIN INHERIT
    PASSWORD :'etl_password'
    IN ROLE aiops_ingest;
SQL

    (
        export PGHOST=127.0.0.1 PGPORT="$PG_TEST_PORT" PGDATABASE=aiops
        export PGUSER=aiops_ingest_ci PGPASSWORD="$ETL_PASSWORD"
        export M2_RUN_PG_INTEGRATION=1
        python_bin="${ETL_TEST_PYTHON:-python3}"

        echo "Running ETL PostgreSQL integration tests"
        "$python_bin" -m unittest discover \
            -s tests/data -p 'test_etl_integration.py' -v

        if [[ -f tests/data/test_run_repository.py ]]; then
            echo "Running ground-truth PostgreSQL integration tests"
            AIOPS_TEST_RUN_DB=1 "$python_bin" -m unittest discover \
                -s tests/data -p 'test_run_repository.py' -v
        else
            echo "Skipping ground-truth tests: test_run_repository.py is absent"
        fi
    )
fi

# Verify that synthetic rows were rolled back.

COUNTS="$(db -Atc "
    SELECT
        (SELECT COUNT(*) FROM features),
        (SELECT COUNT(*) FROM analysis_results),
        (SELECT COUNT(*) FROM targets);
")"

if [[ "$COUNTS" != "0|0|4" ]]; then
    echo "FAIL: Unexpected database counts: $COUNTS"
    exit 1
fi

echo "PASS: Synthetic data removed"
echo "PASS: Target catalog contains four targets"
echo "ALL SQL SMOKE TESTS PASSED"
