#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

cd "$(dirname "$0")/../../.."
python_bin=${M2_DEMO_PYTHON:?Set M2_DEMO_PYTHON to the existing ETL virtualenv Python}
test -x "$python_bin"
docker image inspect postgres:17 >/dev/null
revision="$(git rev-parse HEAD)"
scratch=$(mktemp -d /tmp/aiops-m2-demo-XXXXXXXX)
source_pg="m2-demo-source-${scratch##*-}"
restore_pg="m2-demo-restore-${scratch##*-}"
mkdir "$scratch/source" "$scratch/restore" "$scratch/staging" "$scratch/offsite"
trap 'docker stop "$source_pg" "$restore_pg" >/dev/null 2>&1 || true' EXIT
printf 'Synthetic rehearsal workspace: %s\n' "$scratch"

start_pg() {
    local name=$1 user=$2 socket=$3
    docker run -d --rm --network none --name "$name" \
        -e POSTGRES_HOST_AUTH_METHOD=trust -e "POSTGRES_USER=$user" -e POSTGRES_DB=aiops \
        --mount "type=bind,src=$socket,dst=/var/run/postgresql" \
        postgres:17 >/dev/null
    test "$(docker inspect --format '{{.HostConfig.NetworkMode}}' "$name")" = none
    test "$(docker inspect --format '{{len .HostConfig.PortBindings}}' "$name")" = 0
    for attempt in {1..30}; do
        if docker exec "$name" sh -c 'test "$(cat /proc/1/comm)" = postgres' &&
            docker exec "$name" psql -X -qAt -U "$user" -d aiops -c 'SELECT 1' 2>/dev/null | grep -qx 1; then
            return
        fi
        sleep 1
    done
    return 1
}

source_sql() {
    docker exec -i "$source_pg" psql -X -qAt -v ON_ERROR_STOP=1 -U demo_admin -d aiops "$@"
}

restore_sql() {
    docker exec -i "$restore_pg" psql -X -qAt -v ON_ERROR_STOP=1 -U demo_admin -d aiops "$@"
}

demo_python() {
    env -i "PATH=$PATH" "PYTHONPATH=$PWD" "PGHOST=$scratch/source" \
        PGUSER=aiops_ingest_svc PGDATABASE=aiops PYTHONDONTWRITEBYTECODE=1 "$python_bin" "$@"
}

fingerprint() {
    local psql_function=$1 table digest
    for table in targets features experiment_runs analysis_results incidents incident_events notifications cursors; do
        digest=$("$psql_function" -c "COPY (SELECT row_to_json(t)::text FROM public.$table t ORDER BY 1) TO STDOUT" | sha256sum)
        printf '%s %s\n' "$table" "${digest%% *}"
    done
}

start_pg "$source_pg" demo_admin "$scratch/source"
for migration in data/migrations/*.sql; do
    source_sql < "$migration"
done
source_sql < data/catalog/seed_targets.sql
source_sql <<'SQL'
CREATE ROLE aiops_ingest_svc LOGIN IN ROLE aiops_ingest;
CREATE ROLE aiops_ml_svc LOGIN IN ROLE aiops_ml;
CREATE ROLE aiops_api_svc LOGIN IN ROLE aiops_api;
CREATE ROLE aiops_grafana_svc LOGIN IN ROLE aiops_grafana;
SQL

demo_python docs/m2/demo/fixture.py "$scratch/synthetic-approvals.json" | tee "$scratch/etl-proof.json"
dataset_args=(
    --start 2000-01-02T00:00:00Z --end 2000-01-02T01:00:00Z
    --target s3.lab-api
    --train-end 2000-01-02T00:10:00Z --validation-end 2000-01-02T00:36:00Z
    --history-s 360 --forecast-horizon-s 300
    --approvals "$scratch/synthetic-approvals.json"
)
demo_python -m data.datasets.build_dataset "${dataset_args[@]}" > "$scratch/dry-run.txt"
test -z "$(find "$scratch/staging" -mindepth 1 -print -quit)"
jq -s -e '.[0].ready_for_export and .[0].approved_run_count==3 and .[0].embargo_s==660' \
    <(sed '$d' "$scratch/dry-run.txt") >/dev/null
demo_python -m data.datasets.build_dataset "${dataset_args[@]}" --publish \
    --output-root "$scratch/staging" --version synthetic-m2-rehearsal-v1 \
    --source-revision "$revision" > "$scratch/export.txt"
demo_python docs/m2/demo/verify_dataset.py "$scratch/staging/synthetic-m2-rehearsal-v1" | tee "$scratch/dataset-proof.json"
if demo_python -m data.datasets.build_dataset "${dataset_args[@]}" --publish \
    --output-root "$scratch/staging" --version synthetic-m2-rehearsal-v1 \
    --source-revision "$revision" > "$scratch/immutable-attempt.txt" 2>&1; then
    echo "Fixture export unexpectedly overwrote the version" >&2
    exit 1
fi
grep -Fiq 'already exists' "$scratch/immutable-attempt.txt"
demo_python docs/m2/demo/verify_dataset.py "$scratch/staging/synthetic-m2-rehearsal-v1" > "$scratch/rechecked-dataset.json"
cmp "$scratch/dataset-proof.json" "$scratch/rechecked-dataset.json"

fingerprint source_sql > "$scratch/offsite/source-tables.sha256"
docker exec "$source_pg" pg_dump -U demo_admin -d aiops --format=custom > "$scratch/offsite/database.dump"
docker exec "$source_pg" pg_dumpall -U demo_admin --roles-only --no-role-passwords > "$scratch/offsite/roles.sql"
(
    cd "$scratch/offsite"
    sha256sum database.dump roles.sql source-tables.sha256 > SHA256SUMS
)
docker stop "$source_pg" >/dev/null
(
    cd "$scratch/offsite"
    sha256sum -c SHA256SUMS
)
start_pg "$restore_pg" demo_admin "$scratch/restore"
test "$(grep -xc 'CREATE ROLE demo_admin;' "$scratch/offsite/roles.sql")" = 1
sed '/^CREATE ROLE demo_admin;$/d' "$scratch/offsite/roles.sql" | restore_sql
docker exec -i "$restore_pg" pg_restore -U demo_admin -d aiops --exit-on-error < "$scratch/offsite/database.dump"
fingerprint restore_sql > "$scratch/restore-tables.sha256"
cmp "$scratch/offsite/source-tables.sha256" "$scratch/restore-tables.sha256"

restored_counts=$(restore_sql -c "SELECT json_build_object('features',(SELECT count(*) FROM features),'runs',(SELECT count(*) FROM experiment_runs),'cursors',(SELECT count(*) FROM cursors),'prometheus_cursor_utc',(SELECT committed_until FROM cursors WHERE source='m2-demo-prometheus'))")
jq -e '.features==240 and .runs==3 and .cursors==1 and .prometheus_cursor_utc=="2000-01-02T01:00:00+00:00"' <<< "$restored_counts" >/dev/null
grants=$(restore_sql <<'SQL'
SELECT has_table_privilege('aiops_ingest_svc','public.features','INSERT')
   AND has_table_privilege('aiops_ml_svc','public.features','SELECT')
   AND NOT has_table_privilege('aiops_ml_svc','public.features','DELETE')
   AND has_table_privilege('aiops_api_svc','public.incidents','INSERT')
   AND NOT has_table_privilege('aiops_api_svc','public.incidents','DELETE')
   AND has_table_privilege('aiops_grafana_svc','public.v_target_health','SELECT')
   AND (SELECT relrowsecurity FROM pg_class WHERE oid='public.cursors'::regclass);
SQL
)
test "$grants" = t
jq -n --arg tested_utc "$(date -u +%FT%TZ)" --arg revision "$revision" \
    --slurpfile etl "$scratch/etl-proof.json" --slurpfile dataset "$scratch/dataset-proof.json" \
    --argjson restore "$restored_counts" \
    '{synthetic:true,tested_utc:$tested_utc,source_revision:$revision,etl:$etl[0],dataset:$dataset[0],
      immutable_version_rejected:true,restore:($restore+{verified_table_fingerprints:8,
      verified_archive_checksums:3,roles_and_grants:true,source_stopped:true,network:"none",published_ports:0})}' \
    | tee "$scratch/rehearsal-proof.json"
