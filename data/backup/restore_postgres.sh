#!/usr/bin/env bash
#
# AIOps M2 - Isolated PostgreSQL disaster recovery test.
#
# Run from the personal workstation.
#
# Usage:
#   restore_postgres.sh BACKUP_ID [s2|offsite]
#
# Restores an encrypted backup into an isolated disposable
# PostgreSQL container. The default source is S2; offsite
# mode uses the local encrypted replica and requires no SSH
# connection to CloudLab.
#
# Never connects to production PostgreSQL.

set -Eeuo pipefail

umask 077

log() {
    printf '[%s] %s\n' \
        "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" \
        "$*" >&2
}

fail() {
    log "ERROR: $*"
    exit 1
}

if [[ $# -lt 1 || $# -gt 2 ]]; then
    echo "Usage: $0 BACKUP_ID [s2|offsite]" >&2
    exit 2
fi

BACKUP_ID="$1"
RESTORE_SOURCE="${2:-s2}"

[[ "$RESTORE_SOURCE" == "s2" || "$RESTORE_SOURCE" == "offsite" ]] \
    || fail "Restore source must be s2 or offsite"

[[ "$BACKUP_ID" =~ ^aiops-[0-9]{8}T[0-9]{6}Z-[0-9]+$ ]] \
    || fail "Invalid backup identifier"

SCRIPT_DIR="$(
    cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
    pwd
)"

VERIFIER="$SCRIPT_DIR/verify_backup.sh"

LOCAL_ROOT="${AIOPS_LOCAL_BACKUP_ROOT:-$HOME/.local/share/aiops/m2-backups}"

GPG_HOME="${AIOPS_GPG_HOME:-$HOME/.config/aiops/m2-backup-gnupg}"

REPORT_ROOT="${AIOPS_RESTORE_REPORT_ROOT:-$HOME/.local/share/aiops/m2-restore-reports}"

LOCAL_BACKUP="$LOCAL_ROOT/$BACKUP_ID"

POSTGRES_IMAGE="postgres:17"

RESTORE_USER="aiops_admin"

RESTORE_DB="aiops"

CONTAINER_NAME="m2-restore-$(date -u '+%Y%m%dT%H%M%SZ')-$$"

CONTAINER_ID=""

WORK_DIR=""

RPO_TARGET_S=3600

RTO_TARGET_S=900


cleanup() {

    local rc=$?

    trap - EXIT

    if [[ -n "$CONTAINER_ID" ]]; then

        log "Removing disposable restore container"

        docker rm -f -v "$CONTAINER_ID" \
            >/dev/null 2>&1 || true
    fi

    if [[ -n "$WORK_DIR" && -d "$WORK_DIR" ]]; then

        rm -rf -- "$WORK_DIR"
    fi

    if (( rc != 0 )); then

        log "Restore test failed"
    fi

    exit "$rc"
}

trap cleanup EXIT

trap 'exit 130' INT

trap 'exit 143' TERM


# ----------------------------------------------------------
# 1. Prerequisites
# ----------------------------------------------------------

for cmd in \
    docker gpg python3 \
    sha256sum tar timeout cp \
    mktemp date stat
do

    command -v "$cmd" >/dev/null 2>&1 \
        || fail "Missing command: $cmd"
done

if [[ "$RESTORE_SOURCE" == "s2" ]]; then
    command -v ssh >/dev/null 2>&1 \
        || fail "Missing command: ssh"
fi

[[ -x "$VERIFIER" ]] \
    || fail "Backup verifier unavailable"

[[ -d "$GPG_HOME" ]] \
    || fail "GPG keyring not found"

[[ -f "$LOCAL_BACKUP/SHA256SUMS" ]] \
    || fail "Trusted local checksum unavailable"

[[ -f "$LOCAL_BACKUP/backup.tar.gpg" ]] \
    || fail "Local encrypted backup unavailable"

docker info >/dev/null \
    || fail "Local Docker unavailable"

docker image inspect "$POSTGRES_IMAGE" \
    >/dev/null 2>&1 \
    || fail "Run docker pull postgres:17 first"

install -d -m 700 "$REPORT_ROOT"

[[ ! -L "$REPORT_ROOT" ]] \
    || fail "Invalid report directory"

[[ "$(stat -c '%a' "$REPORT_ROOT")" == "700" ]] \
    || fail "Report directory must use mode 700"

EXPECTED_DIGEST="$(
    sha256sum "$LOCAL_BACKUP/backup.tar.gpg" |
    awk '{print $1}'
)"

[[ "$EXPECTED_DIGEST" =~ ^[0-9a-f]{64}$ ]] \
    || fail "Invalid local checksum"

[[ "$(cat "$LOCAL_BACKUP/SHA256SUMS")" \
    == "$EXPECTED_DIGEST  backup.tar.gpg" ]] \
    || fail "Local encrypted backup checksum mismatch"

WORK_DIR="$(mktemp -d)"

chmod 700 "$WORK_DIR"

if [[ "$RESTORE_SOURCE" == "s2" ]]; then
    SSH=(
        ssh
        -T
        -o BatchMode=yes
        -o ConnectTimeout=10
        -o ServerAliveInterval=15
        -o ServerAliveCountMax=3
    )
fi


# ----------------------------------------------------------
# 2. Start simulated recovery measurement
# ----------------------------------------------------------

FAILURE_UTC="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"

SECONDS=0

log "Starting simulated recovery"

log "Recovery source: $RESTORE_SOURCE"


# ----------------------------------------------------------
# 3. Retrieve encrypted backup from the selected source
# ----------------------------------------------------------

if [[ "$RESTORE_SOURCE" == "s2" ]]; then

    "${SSH[@]}" node-1 \
        "cat /srv/aiops/m2-backups/$BACKUP_ID/backup.tar.gpg" \
        > "$WORK_DIR/backup.tar.gpg"

    ACTUAL_DIGEST="$(
        sha256sum "$WORK_DIR/backup.tar.gpg" |
        awk '{print $1}'
    )"

    [[ "$ACTUAL_DIGEST" == "$EXPECTED_DIGEST" ]] \
        || fail "Retrieved S2 backup checksum mismatch"

    log "PASS: S2 encrypted archive checksum"

else

    cp -- "$LOCAL_BACKUP/backup.tar.gpg" \
        "$WORK_DIR/backup.tar.gpg"

    ACTUAL_DIGEST="$(
        sha256sum "$WORK_DIR/backup.tar.gpg" |
        awk '{print $1}'
    )"

    [[ "$ACTUAL_DIGEST" == "$EXPECTED_DIGEST" ]] \
        || fail "Offsite encrypted archive checksum mismatch"

    log "PASS: Independent offsite archive checksum"

fi


# ----------------------------------------------------------
# 4. Decrypt and verify backup
# ----------------------------------------------------------

log "Decrypting backup"

gpg \
    --homedir "$GPG_HOME" \
    --decrypt "$WORK_DIR/backup.tar.gpg" \
    > "$WORK_DIR/backup.tar"

tar \
    --no-same-owner \
    --no-same-permissions \
    -xf "$WORK_DIR/backup.tar" \
    -C "$WORK_DIR"

BACKUP_DIR="$WORK_DIR/$BACKUP_ID"

"$VERIFIER" "$BACKUP_DIR"

log "PASS: Decrypted backup verified"


# ----------------------------------------------------------
# 5. Start isolated PostgreSQL instance
# ----------------------------------------------------------

log "Creating isolated PostgreSQL container"

CONTAINER_ID="$(
    docker run \
        --detach \
        --rm \
        --pull=never \
        --name "$CONTAINER_NAME" \
        --network none \
        --label aiops.m2.restore-test=true \
        --env POSTGRES_USER="$RESTORE_USER" \
        --env POSTGRES_DB=postgres \
        --env POSTGRES_HOST_AUTH_METHOD=trust \
        --env TZ=UTC \
        "$POSTGRES_IMAGE" \
        -c "listen_addresses="
)"

[[ "$CONTAINER_ID" =~ ^[0-9a-f]{64}$ ]] \
    || fail "Invalid restore container ID"

NETWORK_MODE="$(
    docker inspect \
        --format '{{.HostConfig.NetworkMode}}' \
        "$CONTAINER_ID"
)"

[[ "$NETWORK_MODE" == "none" ]] \
    || fail "Restore container is not isolated"

[[ -z "$(docker port "$CONTAINER_ID")" ]] \
    || fail "Restore container has a published port"

log "PASS: No network access or published ports"


# ----------------------------------------------------------
# 6. Wait for final PostgreSQL initialization
# ----------------------------------------------------------

READY=0

for attempt in $(seq 1 60); do

    if docker exec "$CONTAINER_ID" \
        sh -c '
            test "$(cat /proc/1/comm)" = postgres &&
            pg_isready \
                -h /var/run/postgresql \
                -U "$1" \
                -d postgres
        ' sh "$RESTORE_USER" >/dev/null 2>&1
    then

        READY=1

        break
    fi

    sleep 2
done

(( READY == 1 )) \
    || fail "Isolated PostgreSQL failed to start"

log "PASS: Restore PostgreSQL is ready"


# ----------------------------------------------------------
# 7. Restore global objects and service roles
# ----------------------------------------------------------

log "Restoring PostgreSQL roles and global objects"

# The bootstrap superuser already exists in the new cluster.
# Skip only its CREATE ROLE statement.
# Preserve all ALTER ROLE statements and original grants.

BOOTSTRAP_ROLE_COUNT="$(
    grep -xc 'CREATE ROLE aiops_admin;' \
        "$BACKUP_DIR/globals.sql" || true
)"

[[ "$BOOTSTRAP_ROLE_COUNT" == "1" ]] \
    || fail "Unexpected bootstrap role definition"

sed '/^CREATE ROLE aiops_admin;$/d' \
    "$BACKUP_DIR/globals.sql" \
    > "$WORK_DIR/globals.restore.sql"

chmod 600 "$WORK_DIR/globals.restore.sql"

timeout --kill-after=10s 120 \
    docker exec -i "$CONTAINER_ID" \
    psql \
    -X \
    --no-password \
    -U "$RESTORE_USER" \
    -d postgres \
    -v ON_ERROR_STOP=1 \
    < "$WORK_DIR/globals.restore.sql"

log "PASS: Global objects restored"


# ----------------------------------------------------------
# 8. Restore original database
# ----------------------------------------------------------

log "Restoring database archive"

timeout --kill-after=10s 300 \
    docker exec -i "$CONTAINER_ID" \
    pg_restore \
    --no-password \
    --username="$RESTORE_USER" \
    --dbname=postgres \
    --create \
    --exit-on-error \
    < "$BACKUP_DIR/database.dump"

log "PASS: Database archive restored"


# ----------------------------------------------------------
# 9. Read restored table counts and checkpoints
# ----------------------------------------------------------

log "Collecting restored database metadata"

docker exec -i "$CONTAINER_ID" \
    psql \
    -X \
    -qAt \
    --no-password \
    -U "$RESTORE_USER" \
    -d "$RESTORE_DB" \
    -v ON_ERROR_STOP=1 \
    > "$WORK_DIR/restored.json" <<'SQL'

SET TIME ZONE 'UTC';

SELECT format(
    'SELECT jsonb_build_object(
        ''table_counts'',
        jsonb_object_agg(table_name, row_count),
        ''cursors'',
        (
            SELECT COALESCE(
                jsonb_agg(to_jsonb(c) ORDER BY source),
                ''[]''::jsonb
            )
            FROM public.cursors AS c
        )
    )
    FROM (%s) AS counts;',
    string_agg(
        format(
            'SELECT %L AS table_name,
                    COUNT(*) AS row_count
             FROM %I.%I',
            schemaname || '.' || tablename,
            schemaname,
            tablename
        ),
        ' UNION ALL '
        ORDER BY tablename
    )
)
FROM pg_tables
WHERE schemaname = 'public'
\gexec
SQL


# ----------------------------------------------------------
# 10. Compare restored data with original manifest
# ----------------------------------------------------------

python3 - \
    "$BACKUP_DIR/manifest.json" \
    "$WORK_DIR/restored.json" <<'PY'
import json
import sys

from pathlib import Path


manifest = json.loads(
    Path(sys.argv[1]).read_text(
        encoding="utf-8"
    )
)

restored = json.loads(
    Path(sys.argv[2]).read_text(
        encoding="utf-8"
    )
)

expected = manifest["table_counts"]

actual = restored["table_counts"]

if set(expected) != set(actual):

    raise SystemExit(
        "ERROR: Restored table inventory mismatch"
    )

for table in sorted(expected):

    if expected[table] != actual[table]:

        raise SystemExit(
            f"ERROR: {table}: "
            f"expected={expected[table]}, "
            f"restored={actual[table]}"
        )

    print(
        f"PASS: {table}: "
        f"{actual[table]} rows"
    )

if manifest["cursors"] != restored["cursors"]:

    raise SystemExit(
        "ERROR: Restored cursors mismatch"
    )

print("PASS: All original cursors restored")

print("PASS: All table counts match the backup snapshot")
PY


# ----------------------------------------------------------
# 11. Verify restored privileges
# ----------------------------------------------------------

log "Validating restored service permissions"

PRIVILEGES="$(
    docker exec "$CONTAINER_ID" \
        psql \
        -X \
        -qAt \
        --no-password \
        -U "$RESTORE_USER" \
        -d "$RESTORE_DB" \
        -v ON_ERROR_STOP=1 \
        -c "
        SELECT
            has_table_privilege(
                'aiops_ingest_svc',
                'public.features',
                'INSERT'
            )
            AND
            has_table_privilege(
                'aiops_ml_svc',
                'public.features',
                'SELECT'
            )
            AND
            has_table_privilege(
                'aiops_ml_svc',
                'public.analysis_results',
                'INSERT'
            )
            AND
            NOT has_table_privilege(
                'aiops_ml_svc',
                'public.features',
                'DELETE'
            )
            AND
            has_table_privilege(
                'aiops_grafana_svc',
                'public.v_target_health',
                'SELECT'
            )
            AND
            NOT has_table_privilege(
                'aiops_grafana_svc',
                'public.features',
                'INSERT'
            )
            AND has_table_privilege('aiops_api_svc', 'public.incidents', 'INSERT')
            AND has_table_privilege('aiops_api_svc', 'public.incidents', 'UPDATE')
            AND NOT has_table_privilege('aiops_api_svc', 'public.incidents', 'DELETE')
            AND has_table_privilege('aiops_api_svc', 'public.incident_events', 'INSERT')
            AND NOT has_table_privilege('aiops_api_svc', 'public.analysis_results', 'INSERT')
            AND NOT has_table_privilege('aiops_grafana_svc', 'public.incidents', 'SELECT')
            AND (SELECT relrowsecurity FROM pg_class WHERE oid = 'public.cursors'::regclass)
            AND EXISTS (
                SELECT 1 FROM pg_policies
                WHERE schemaname = 'public'
                  AND tablename = 'cursors'
                  AND policyname = 'cursors_incident_worker_policy'
                  AND 'aiops_api' = ANY(roles)
            );
        "
)"

[[ "$PRIVILEGES" == "t" ]] \
    || fail "Restored service privilege validation failed"

log "PASS: Service permissions restored"


# ----------------------------------------------------------
# 12. Verify password hashes are excluded
# ----------------------------------------------------------

PASSWORD_COUNT="$(
    docker exec "$CONTAINER_ID" \
        psql \
        -X \
        -qAt \
        --no-password \
        -U "$RESTORE_USER" \
        -d postgres \
        -v ON_ERROR_STOP=1 \
        -c "
        SELECT COUNT(*)
        FROM pg_authid
        WHERE LEFT(rolname, 6) = 'aiops_'
          AND rolpassword IS NOT NULL;
        "
)"

[[ "$PASSWORD_COUNT" == "0" ]] \
    || fail "Unexpected password hashes restored"

log "PASS: No AIOps role password hashes restored"


# ----------------------------------------------------------
# 13. Measure simulated RPO and RTO
# ----------------------------------------------------------

RECOVERED_UTC="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"

RTO_S="$SECONDS"

REPORT_PATH="$(mktemp \
    "$REPORT_ROOT/restore-${BACKUP_ID}-XXXXXX.json")"

python3 - \
    "$BACKUP_DIR/manifest.json" \
    "$WORK_DIR/restored.json" \
    "$REPORT_PATH" \
    "$RESTORE_SOURCE" \
    "$FAILURE_UTC" \
    "$RECOVERED_UTC" \
    "$RTO_S" \
    "$EXPECTED_DIGEST" \
    "$RPO_TARGET_S" \
    "$RTO_TARGET_S" <<'PY'
import json
import sys

from datetime import datetime

from pathlib import Path


(
    manifest_path,
    restored_path,
    report_path,
    restore_source,
    failure_utc,
    recovered_utc,
    rto_s,
    encrypted_digest,
    rpo_target,
    rto_target,
) = sys.argv[1:]

manifest = json.loads(
    Path(manifest_path).read_text(
        encoding="utf-8"
    )
)

restored = json.loads(
    Path(restored_path).read_text(
        encoding="utf-8"
    )
)


def parse_utc(value):

    return datetime.fromisoformat(
        value.replace("Z", "+00:00")
    )


rpo_s = (
    parse_utc(failure_utc)
    - parse_utc(manifest["snapshot_utc"])
).total_seconds()

if rpo_s < 0:

    raise SystemExit(
        "ERROR: Clock mismatch or invalid snapshot time"
    )

rto_s = int(rto_s)

rpo_target = int(rpo_target)

rto_target = int(rto_target)

source_names = {
    "s2": "cloudlab-s2-encrypted-backup",
    "offsite": "workstation-offsite-replica",
}

if restore_source not in source_names:
    raise SystemExit("ERROR: Unsupported restore source in report")

report = {
    "report_version": 1,
    "event": "isolated_restore_verified",
    "backup_id": manifest["backup_id"],
    "source": source_names[restore_source],
    "restore_environment": "local-isolated-docker",
    "simulation": True,
    "snapshot_utc": manifest["snapshot_utc"],
    "simulated_failure_utc": failure_utc,
    "recovered_utc": recovered_utc,
    "rpo_s": round(rpo_s, 3),
    "rto_s": rto_s,
    "rpo_target_s": rpo_target,
    "rto_target_s": rto_target,
    "rpo_target_met": rpo_s <= rpo_target,
    "rto_target_met": rto_s <= rto_target,
    "encrypted_archive_sha256": encrypted_digest,
    "archive_integrity_verified": True,
    "table_counts_match": True,
    "cursors_match": True,
    "service_privileges_verified": True,
    "role_password_hashes_excluded": True,
    "restored_table_counts": restored["table_counts"],
    "restored_cursors": restored["cursors"],
}

Path(report_path).write_text(
    json.dumps(
        report,
        indent=2,
        sort_keys=True,
        allow_nan=False,
    ) + "\n",
    encoding="utf-8",
)

print()
print(json.dumps(report, indent=2))

print()
print(
    "RPO:",
    "PASS" if report["rpo_target_met"] else "TARGET MISSED",
)

print(
    "RTO:",
    "PASS" if report["rto_target_met"] else "TARGET MISSED",
)
PY

chmod 600 "$REPORT_PATH"

log "Restore report: $REPORT_PATH"

printf '\nALL POSTGRESQL RESTORE VERIFICATIONS PASSED\n'

printf 'Report: %s\n' "$REPORT_PATH"
