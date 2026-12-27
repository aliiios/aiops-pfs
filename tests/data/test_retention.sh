
#!/usr/bin/env bash
#
# AIOps M2 - Retention safety tests.
# Never accesses CloudLab or production backups.

set -Eeuo pipefail

umask 077

REPO_ROOT="$(
    cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
    pwd
)"

RETENTION="$REPO_ROOT/data/backup/retention.sh"

TEST_ROOT="$(mktemp -d)"

trap 'rm -rf -- "$TEST_ROOT"' EXIT

ROOT="$TEST_ROOT/backups"

mkdir -m 700 "$ROOT" "$ROOT/.encrypted"

export AIOPS_BACKUP_ROOT="$ROOT"

export AIOPS_RETENTION_KEEP_DAYS=1

export AIOPS_RETENTION_KEEP_MIN=1

ELIGIBLE="aiops-20000101T120000Z-100"

UNREPLICATED="aiops-20000102T120000Z-101"

NO_PROOF="aiops-20000103T120000Z-102"

CORRUPTED="aiops-20000104T120000Z-103"

RECENT="aiops-$(date -u +%Y%m%dT%H%M%SZ)-105"

FINGERPRINT="$(printf 'A%.0s' {1..40})"


create_backup() {

    local id="$1"

    local replicated="$2"

    local directory="$ROOT/$id"

    mkdir -m 700 "$directory"

    printf 'PGDMPsynthetic-test-data\n' \
        > "$directory/database.dump"

    printf 'Synthetic archive catalog\n' \
        > "$directory/database.toc"

    printf 'Synthetic global objects\n' \
        > "$directory/globals.sql"

    python3 - "$directory" "$id" <<'PY'
import json
import sys

from pathlib import Path


root = Path(sys.argv[1])

backup_id = sys.argv[2]

files = {
    name: {
        "size_bytes": (root / name).stat().st_size,
    }
    for name in (
        "database.dump",
        "database.toc",
        "globals.sql",
    )
}

manifest = {
    "manifest_version": 1,
    "backup_id": backup_id,
    "database": "aiops",
    "source": "cloudlab-s1",
    "format": "postgresql-custom",
    "postgresql_version": "pg_dump (PostgreSQL) 17.12",
    "started_utc": "2026-01-01T00:00:00Z",
    "snapshot_utc": "2026-01-01T00:00:00Z",
    "completed_utc": "2026-01-01T00:00:01Z",
    "duration_s": 1,
    "snapshot_consistent": True,
    "globals_same_snapshot": False,
    "role_passwords_included": False,
    "files": files,
    "table_counts": {
        f"public.{table}": 0
        for table in (
            "targets",
            "features",
            "cursors",
            "analysis_results",
            "experiment_runs",
            "incidents",
            "notifications",
            "incident_events",
        )
    },
    "cursors": [],
}

(root / "manifest.json").write_text(
    json.dumps(manifest) + "\n",
    encoding="utf-8",
)
PY

    (
        cd "$directory"

        sha256sum \
            database.dump \
            database.toc \
            globals.sql \
            manifest.json \
            > SHA256SUMS
    )

    chmod 600 "$directory/"*

    if [[ "$replicated" == "yes" ]]; then

        local encrypted="$ROOT/.encrypted/$id"

        mkdir -m 700 "$encrypted"

        printf 'synthetic-encrypted-data-%s\n' "$id" \
            > "$encrypted/backup.tar.gpg"

        printf '%s\n' "$FINGERPRINT" \
            > "$encrypted/recipient.fingerprint"

        (
            cd "$encrypted"

            sha256sum backup.tar.gpg > SHA256SUMS
        )

        local digest

        digest="$(
            sha256sum "$encrypted/backup.tar.gpg" |
            awk '{print $1}'
        )"

        printf 'ACK %s %s\n' "$id" "$digest" \
            > "$encrypted/S2_RECEIPT"

        chmod 600 "$encrypted/"*
    fi
}


create_backup "$ELIGIBLE" yes

create_backup "$UNREPLICATED" no

create_backup "$NO_PROOF" yes

create_backup "$CORRUPTED" yes

create_backup "$RECENT" yes

printf 'legacy backup\n' > "$ROOT/manual-backup.dump"

printf 'corruption\n' \
    >> "$ROOT/.encrypted/$CORRUPTED/backup.tar.gpg"


# ----------------------------------------------------------
# Test 1: Dry-run does not delete any backup
# ----------------------------------------------------------

PLAN="$(bash "$RETENTION" --dry-run)"

[[ -d "$ROOT/$ELIGIBLE" ]]

[[ -d "$ROOT/$NO_PROOF" ]]

[[ "$PLAN" == *"CANDIDATE $ELIGIBLE "* ]]

[[ "$PLAN" == *"CANDIDATE $NO_PROOF "* ]]

echo "PASS: Dry-run preserves all files"


# ----------------------------------------------------------
# Test 2: Protected backups are excluded
# ----------------------------------------------------------

[[ "$PLAN" != *"CANDIDATE $UNREPLICATED "* ]]

[[ "$PLAN" != *"CANDIDATE $CORRUPTED "* ]]

[[ "$PLAN" != *"CANDIDATE $RECENT "* ]]

echo "PASS: Unreplicated, corrupted and recent backups excluded"


# ----------------------------------------------------------
# Test 3: Apply without evidence changes nothing
# ----------------------------------------------------------

bash "$RETENTION" --apply </dev/null

[[ -d "$ROOT/$ELIGIBLE" ]]

echo "PASS: Apply without evidence preserves backups"


# ----------------------------------------------------------
# Test 4: Incorrect evidence prevents deletion
# ----------------------------------------------------------

WRONG_DIGEST="$(printf '0%.0s' {1..64})"

printf '%s %s %s\n' \
    "$ELIGIBLE" "$WRONG_DIGEST" "$FINGERPRINT" |
bash "$RETENTION" --apply

[[ -d "$ROOT/$ELIGIBLE" ]]

echo "PASS: Invalid replication proof rejected"


# ----------------------------------------------------------
# Test 5: Only correctly authorized backup is deleted
# ----------------------------------------------------------

DIGEST="$(
    sha256sum \
        "$ROOT/.encrypted/$ELIGIBLE/backup.tar.gpg" |
    awk '{print $1}'
)"

printf '%s %s %s\n' \
    "$ELIGIBLE" "$DIGEST" "$FINGERPRINT" |
bash "$RETENTION" --apply

[[ ! -e "$ROOT/$ELIGIBLE" ]]

[[ ! -e "$ROOT/.encrypted/$ELIGIBLE" ]]

[[ -d "$ROOT/$UNREPLICATED" ]]

[[ -d "$ROOT/$NO_PROOF" ]]

[[ -d "$ROOT/$CORRUPTED" ]]

[[ -d "$ROOT/$RECENT" ]]

[[ -f "$ROOT/manual-backup.dump" ]]

echo "PASS: Only authorized expired backup removed"


# ----------------------------------------------------------
# Test 6: Replay is safe
# ----------------------------------------------------------

printf '%s %s %s\n' \
    "$ELIGIBLE" "$DIGEST" "$FINGERPRINT" |
bash "$RETENTION" --apply

[[ -d "$ROOT/$RECENT" ]]

[[ -d "$ROOT/$NO_PROOF" ]]

echo "PASS: Retention replay is safe"

echo

echo "ALL 6 RETENTION TESTS PASSED"
