
#!/usr/bin/env bash
#
# AIOps M2 - PostgreSQL consistent backup.
#
# Creates a custom PostgreSQL archive, cluster globals,
# snapshot metadata and SHA-256 checksums.
#
# Production PostgreSQL and ETL remain operational.

set -Eeuo pipefail

umask 077

# Prevent accidental reads from the controlling terminal.
exec </dev/null

BACKUP_ROOT="${AIOPS_BACKUP_ROOT:-/srv/aiops/m2/backups}"

POSTGRES_CONTAINER="${AIOPS_POSTGRES_CONTAINER:-aiops-m2-s1-postgres-1}"

DB_NAME="aiops"
DB_USER="aiops_admin"

STAGING_DIR=""
SNAPSHOT_PID=""

log() {
    printf '[%s] %s\n' \
        "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" \
        "$*" >&2
}

fail() {
    log "ERROR: $*"
    exit 1
}

cleanup() {
    local rc=$?

    trap - EXIT

    if [[ -n "$SNAPSHOT_PID" ]]; then

        kill -TERM "$SNAPSHOT_PID" \
            2>/dev/null || true

        wait "$SNAPSHOT_PID" \
            2>/dev/null || true
    fi

    if [[ -n "$STAGING_DIR" && -d "$STAGING_DIR" ]]; then
        rm -rf -- "$STAGING_DIR"
    fi

    if (( rc != 0 )); then
        log "Backup failed; no incomplete archive published"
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
    sudo docker python3 sha256sum \
    flock timeout mktemp stat date \
    chmod mv rm id
do
    command -v "$cmd" >/dev/null 2>&1 \
        || fail "Required command missing: $cmd"
done

[[ -d "$BACKUP_ROOT" && ! -L "$BACKUP_ROOT" ]] \
    || fail "Invalid backup directory: $BACKUP_ROOT"

[[ "$(stat -c '%a' "$BACKUP_ROOT")" == "700" ]] \
    || fail "Backup directory must use mode 700"

[[ "$(stat -c '%u' "$BACKUP_ROOT")" == "$(id -u)" ]] \
    || fail "Backup directory must belong to the current user"

sudo -n true \
    || fail "Non-interactive sudo unavailable"


# ----------------------------------------------------------
# 2. Acquire exclusive backup lock
# ----------------------------------------------------------

exec 9>>"$BACKUP_ROOT/.backup.lock"

flock -n 9 \
    || fail "Another backup is already running"


# ----------------------------------------------------------
# 3. Identify production PostgreSQL
# ----------------------------------------------------------

log "Validating PostgreSQL container"

CONTAINER_INFO="$(
    timeout --kill-after=5s 15 \
        sudo -n docker inspect \
        --type container \
        --format \
        '{{.Id}}|{{index .Config.Labels "com.docker.compose.project"}}|{{index .Config.Labels "com.docker.compose.service"}}|{{.State.Running}}' \
        "$POSTGRES_CONTAINER" \
        </dev/null 9>&-
)"

IFS='|' read -r \
    CONTAINER_ID \
    COMPOSE_PROJECT \
    COMPOSE_SERVICE \
    CONTAINER_RUNNING \
    <<< "$CONTAINER_INFO"

[[ "$CONTAINER_ID" =~ ^[0-9a-f]{64}$ ]] \
    || fail "Invalid PostgreSQL container ID"

[[ "$COMPOSE_PROJECT" == "aiops-m2-s1" ]] \
    || fail "Unexpected Compose project"

[[ "$COMPOSE_SERVICE" == "postgres" ]] \
    || fail "Unexpected Compose service"

[[ "$CONTAINER_RUNNING" == "true" ]] \
    || fail "PostgreSQL container is not running"

DOCKER_EXEC=(
    sudo -n docker exec
)

timeout --kill-after=5s 15 \
    "${DOCKER_EXEC[@]}" "$CONTAINER_ID" \
    pg_isready \
    -U "$DB_USER" \
    -d "$DB_NAME" \
    -t 5 \
    </dev/null >/dev/null 9>&- \
    || fail "PostgreSQL is not ready"


# ----------------------------------------------------------
# 4. Prepare temporary backup directory
# ----------------------------------------------------------

STARTED_UTC="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
STARTED_SECONDS="$SECONDS"

BACKUP_ID="aiops-$(date -u '+%Y%m%dT%H%M%SZ')-$$"

FINAL_DIR="$BACKUP_ROOT/$BACKUP_ID"

[[ ! -e "$FINAL_DIR" ]] \
    || fail "Backup version already exists"

STAGING_DIR="$(mktemp -d "$BACKUP_ROOT/.pending.XXXXXXXX")"

chmod 700 "$STAGING_DIR"

log "Starting backup: $BACKUP_ID"


# ----------------------------------------------------------
# 5. Open read-only snapshot transaction
# ----------------------------------------------------------

# The snapshot transaction remains open until pg_dump
# has completed.
#
# The lock descriptor is closed before executing Docker,
# preventing orphaned Docker processes from retaining it.

coproc BACKUP_SNAPSHOT {

    exec timeout --kill-after=10s 600 \
        "${DOCKER_EXEC[@]}" \
        -i "$CONTAINER_ID" \
        psql \
        -X \
        -qAt \
        --no-password \
        -U "$DB_USER" \
        -d "$DB_NAME" \
        -v ON_ERROR_STOP=1 \
        9>&-
}

SNAPSHOT_PID="$BACKUP_SNAPSHOT_PID"

exec {SNAPSHOT_IN}>&"${BACKUP_SNAPSHOT[1]}"

exec {SNAPSHOT_OUT}<&"${BACKUP_SNAPSHOT[0]}"

cat >&"$SNAPSHOT_IN" <<'SQL'
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;

SET LOCAL TIME ZONE 'UTC';

SET LOCAL lock_timeout = '10s';

SET LOCAL statement_timeout = '60s';

SET LOCAL idle_in_transaction_session_timeout = '10min';

SELECT
    pg_export_snapshot(),
    to_char(
        transaction_timestamp() AT TIME ZONE 'UTC',
        'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'
    );
SQL

if ! IFS='|' read -r -t 30 \
    SNAPSHOT_ID \
    SNAPSHOT_UTC \
    <&"$SNAPSHOT_OUT"
then
    fail "Could not export PostgreSQL snapshot"
fi

[[ "$SNAPSHOT_ID" =~ ^[0-9A-Fa-f]+-[0-9A-Fa-f]+-[0-9]+$ ]] \
    || fail "Invalid snapshot identifier"

[[ -n "$SNAPSHOT_UTC" ]] \
    || fail "Missing snapshot timestamp"

log "Snapshot exported at $SNAPSHOT_UTC"


# ----------------------------------------------------------
# 6. Capture table counts and ETL checkpoints
# ----------------------------------------------------------

cat >&"$SNAPSHOT_IN" <<'SQL'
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

if ! IFS= read -r -t 90 \
    SNAPSHOT_METADATA \
    <&"$SNAPSHOT_OUT"
then
    fail "Could not obtain snapshot metadata"
fi

printf '%s\n' "$SNAPSHOT_METADATA" \
    > "$STAGING_DIR/snapshot.json"

python3 -m json.tool \
    "$STAGING_DIR/snapshot.json" \
    >/dev/null

log "Snapshot metadata captured"


# ----------------------------------------------------------
# 7. Create consistent database dump
# ----------------------------------------------------------

log "Creating PostgreSQL custom archive"

timeout --kill-after=10s 300 \
    "${DOCKER_EXEC[@]}" "$CONTAINER_ID" \
    pg_dump \
    --no-password \
    -U "$DB_USER" \
    -d "$DB_NAME" \
    --format=custom \
    --snapshot="$SNAPSHOT_ID" \
    --lock-wait-timeout=10s \
    </dev/null \
    > "$STAGING_DIR/database.dump" \
    9>&-

[[ -s "$STAGING_DIR/database.dump" ]] \
    || fail "Database archive is empty"

log "Database archive created"


# ----------------------------------------------------------
# 8. Release snapshot transaction
# ----------------------------------------------------------

printf 'COMMIT;\n\\q\n' >&"$SNAPSHOT_IN"

wait "$SNAPSHOT_PID"

SNAPSHOT_PID=""

exec {SNAPSHOT_IN}>&-

exec {SNAPSHOT_OUT}<&-

log "Snapshot transaction released"


# ----------------------------------------------------------
# 9. Export global objects without role passwords
# ----------------------------------------------------------

log "Exporting PostgreSQL global objects"

timeout --kill-after=10s 60 \
    "${DOCKER_EXEC[@]}" "$CONTAINER_ID" \
    pg_dumpall \
    --no-password \
    -U "$DB_USER" \
    --globals-only \
    --no-role-passwords \
    </dev/null \
    > "$STAGING_DIR/globals.sql" \
    9>&-

[[ -s "$STAGING_DIR/globals.sql" ]] \
    || fail "Global objects export is empty"


# ----------------------------------------------------------
# 10. Validate archive table of contents
# ----------------------------------------------------------

log "Validating PostgreSQL archive"

timeout --kill-after=10s 60 \
    "${DOCKER_EXEC[@]}" \
    -i "$CONTAINER_ID" \
    pg_restore --list \
    < "$STAGING_DIR/database.dump" \
    > "$STAGING_DIR/database.toc" \
    9>&-

[[ -s "$STAGING_DIR/database.toc" ]] \
    || fail "Archive table of contents is empty"

PG_VERSION="$(
    timeout --kill-after=5s 15 \
        "${DOCKER_EXEC[@]}" "$CONTAINER_ID" \
        pg_dump --version \
        </dev/null 9>&-
)"


# ----------------------------------------------------------
# 11. Generate backup manifest
# ----------------------------------------------------------

COMPLETED_UTC="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"

DURATION_S="$((SECONDS - STARTED_SECONDS))"

log "Generating backup manifest"

python3 - \
    "$STAGING_DIR" \
    "$BACKUP_ID" \
    "$DB_NAME" \
    "$STARTED_UTC" \
    "$SNAPSHOT_UTC" \
    "$COMPLETED_UTC" \
    "$DURATION_S" \
    "$PG_VERSION" <<'PY'
import json
import sys

from pathlib import Path


(
    directory,
    backup_id,
    database,
    started_utc,
    snapshot_utc,
    completed_utc,
    duration_s,
    pg_version,
) = sys.argv[1:]


root = Path(directory)

metadata = json.loads(
    (root / "snapshot.json").read_text(
        encoding="utf-8"
    )
)

table_counts = metadata.get("table_counts")

cursors = metadata.get("cursors")

if not isinstance(table_counts, dict) or not table_counts:
    raise ValueError("Missing snapshot table counts")

for table_name, count in table_counts.items():

    if not isinstance(count, int) or count < 0:
        raise ValueError(
            f"Invalid row count for {table_name}"
        )

if not isinstance(cursors, list):
    raise ValueError("Invalid cursor metadata")


files = {}

for name in (
    "database.dump",
    "database.toc",
    "globals.sql",
):

    path = root / name

    size = path.stat().st_size

    if size <= 0:
        raise ValueError(
            f"Empty backup file: {name}"
        )

    files[name] = {
        "size_bytes": size,
    }


manifest = {
    "manifest_version": 1,
    "backup_id": backup_id,
    "database": database,
    "source": "cloudlab-s1",
    "format": "postgresql-custom",
    "postgresql_version": pg_version,
    "started_utc": started_utc,
    "snapshot_utc": snapshot_utc,
    "completed_utc": completed_utc,
    "duration_s": int(duration_s),
    "snapshot_consistent": True,
    "globals_same_snapshot": False,
    "role_passwords_included": False,
    "table_counts": table_counts,
    "cursors": cursors,
    "files": files,
}


(root / "manifest.json").write_text(
    json.dumps(
        manifest,
        indent=2,
        sort_keys=True,
        allow_nan=False,
    ) + "\n",
    encoding="utf-8",
)
PY

rm -- "$STAGING_DIR/snapshot.json"

[[ -s "$STAGING_DIR/manifest.json" ]] \
    || fail "Backup manifest is empty"


# ----------------------------------------------------------
# 12. Generate and verify SHA-256 checksums
# ----------------------------------------------------------

log "Generating SHA-256 checksums"

(
    cd "$STAGING_DIR"

    sha256sum \
        database.dump \
        database.toc \
        globals.sql \
        manifest.json \
        > SHA256SUMS

    sha256sum --check SHA256SUMS >&2
)


# ----------------------------------------------------------
# 13. Protect and publish completed backup
# ----------------------------------------------------------

chmod 600 "$STAGING_DIR/"*

chmod 700 "$STAGING_DIR"

[[ ! -e "$FINAL_DIR" ]] \
    || fail "Backup destination already exists"

# Publish only a complete and verified backup.
mv -T -- "$STAGING_DIR" "$FINAL_DIR"

STAGING_DIR=""

log "Backup completed successfully"

log "Duration: ${DURATION_S}s"

log "Backup directory: $FINAL_DIR"

# stdout returns only the published directory.
printf '%s\n' "$FINAL_DIR"
