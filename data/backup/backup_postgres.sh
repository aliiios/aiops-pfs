
#!/usr/bin/env bash
#
# Create a consistent PostgreSQL backup on CloudLab S1.
#
# Database writes may continue during the backup.
# Row counts and dump share the same exported snapshot.

set -Eeuo pipefail

umask 077

PROJECT_DIR="${AIOPS_PROJECT_DIR:-/srv/aiops/m2/project}"
BACKUP_ROOT="${AIOPS_BACKUP_ROOT:-/srv/aiops/m2/backups}"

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
        kill "$SNAPSHOT_PID" 2>/dev/null || true
        wait "$SNAPSHOT_PID" 2>/dev/null || true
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

# Required host-side commands.
for cmd in \
    sudo docker python3 sha256sum \
    flock timeout mktemp stat date
do
    command -v "$cmd" >/dev/null 2>&1 \
        || fail "Required command missing: $cmd"
done

# Verify deployment files without printing secrets.
[[ -f "$PROJECT_DIR/data/compose.s1.yml" ]] \
    || fail "Compose configuration not found"

[[ -f "$PROJECT_DIR/.env.m2.s1" ]] \
    || fail "S1 environment file not found"

[[ -d "$BACKUP_ROOT" && ! -L "$BACKUP_ROOT" ]] \
    || fail "Backup directory missing or invalid"

[[ "$(stat -c '%a' "$BACKUP_ROOT")" == "700" ]] \
    || fail "Backup directory must use mode 700"

[[ "$(stat -c '%u' "$BACKUP_ROOT")" == "$(id -u)" ]] \
    || fail "Backup directory must belong to the current user"

# Fail immediately if sudo credentials are unavailable.
sudo -n true \
    || fail "Run sudo -v before starting the backup"

cd "$PROJECT_DIR"

DC=(
    sudo -n docker compose
    --env-file .env.m2.s1
    -f data/compose.s1.yml
)

# Prevent concurrent backup executions.
exec 9>"$BACKUP_ROOT/.backup.lock"

flock -n 9 \
    || fail "Another backup is already running"

STARTED_UTC="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
STARTED_EPOCH="$(date +%s)"

BACKUP_ID="aiops-$(date -u '+%Y%m%dT%H%M%SZ')-$$"
FINAL_DIR="$BACKUP_ROOT/$BACKUP_ID"

[[ ! -e "$FINAL_DIR" ]] \
    || fail "Backup version already exists"

STAGING_DIR="$(mktemp -d "$BACKUP_ROOT/.pending.XXXXXXXX")"

log "Starting backup: $BACKUP_ID"

# Check PostgreSQL readiness.
"${DC[@]}" exec -T postgres \
    pg_isready \
    -U "$DB_USER" \
    -d "$DB_NAME" >/dev/null

# Keep a read-only transaction alive while pg_dump imports
# its exported snapshot.
coproc BACKUP_SNAPSHOT {
    exec timeout 600 \
        "${DC[@]}" exec -T postgres \
        psql -X -qAt \
        --no-password \
        -U "$DB_USER" \
        -d "$DB_NAME" \
        -v ON_ERROR_STOP=1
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
    SNAPSHOT_ID SNAPSHOT_UTC \
    <&"$SNAPSHOT_OUT"
then
    fail "Could not export PostgreSQL snapshot"
fi

[[ "$SNAPSHOT_ID" =~ ^[0-9A-Fa-f]+-[0-9A-Fa-f]+-[0-9]+$ ]] \
    || fail "Invalid PostgreSQL snapshot identifier"

[[ -n "$SNAPSHOT_UTC" ]] \
    || fail "Missing snapshot timestamp"

log "Consistent snapshot exported at $SNAPSHOT_UTC"

# Count every public table using the same snapshot.
# Build a JSON document with row counts and ETL watermarks.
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
    fail "Could not obtain snapshot row counts"
fi

printf '%s\n' "$SNAPSHOT_METADATA" \
    > "$STAGING_DIR/snapshot.json"

python3 -m json.tool \
    "$STAGING_DIR/snapshot.json" >/dev/null

# Dump the database with the exact same snapshot.
log "Creating PostgreSQL archive"

timeout 300 \
    "${DC[@]}" exec -T postgres \
    pg_dump \
    --no-password \
    -U "$DB_USER" \
    -d "$DB_NAME" \
    --format=custom \
    --snapshot="$SNAPSHOT_ID" \
    --lock-wait-timeout=10s \
    > "$STAGING_DIR/database.dump"

[[ -s "$STAGING_DIR/database.dump" ]] \
    || fail "Database archive is empty"

# The archive is now complete. Release the snapshot.
printf 'COMMIT;\n\\q\n' >&"$SNAPSHOT_IN"

wait "$SNAPSHOT_PID"

SNAPSHOT_PID=""

exec {SNAPSHOT_IN}>&-
exec {SNAPSHOT_OUT}<&-

# Save cluster roles and global objects separately.
# Password hashes must not be included.
log "Exporting global objects without role passwords"

timeout 60 \
    "${DC[@]}" exec -T postgres \
    pg_dumpall \
    --no-password \
    -U "$DB_USER" \
    --globals-only \
    --no-role-passwords \
    > "$STAGING_DIR/globals.sql"

[[ -s "$STAGING_DIR/globals.sql" ]] \
    || fail "Global objects export is empty"

# Validate that PostgreSQL can read the archive catalog.
log "Validating archive table of contents"

timeout 60 \
    "${DC[@]}" exec -T postgres \
    pg_restore --list \
    < "$STAGING_DIR/database.dump" \
    > "$STAGING_DIR/database.toc"

[[ -s "$STAGING_DIR/database.toc" ]] \
    || fail "Archive table of contents is empty"

PG_VERSION="$(
    "${DC[@]}" exec -T postgres pg_dump --version
)"

COMPLETED_UTC="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
COMPLETED_EPOCH="$(date +%s)"

DURATION_S="$((COMPLETED_EPOCH - STARTED_EPOCH))"

# Generate the immutable backup manifest.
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

if not metadata.get("table_counts"):
    raise ValueError("Missing snapshot row counts")

files = {}

for name in (
    "database.dump",
    "database.toc",
    "globals.sql",
):
    files[name] = {
        "size_bytes": (root / name).stat().st_size,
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
    "table_counts": metadata["table_counts"],
    "cursors": metadata["cursors"],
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

# The metadata is now stored in the manifest.
rm -- "$STAGING_DIR/snapshot.json"

# Produce checksums and verify them before publication.
log "Calculating and validating SHA-256 checksums"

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

chmod 600 "$STAGING_DIR"/*
chmod 700 "$STAGING_DIR"

# Publish only the successfully completed backup.
mv -T -- "$STAGING_DIR" "$FINAL_DIR"

STAGING_DIR=""

log "Backup completed successfully"
log "Duration: ${DURATION_S}s"

# stdout contains the published directory for automation.
printf '%s\n' "$FINAL_DIR"
