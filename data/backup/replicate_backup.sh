
#!/usr/bin/env bash
#
# AIOps M2 - Encrypted PostgreSQL backup replication.
#
# Run from the personal workstation.
#
# Usage:
#   replicate_backup.sh BACKUP_ID RECIPIENT_FINGERPRINT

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

if [[ $# -ne 2 ]]; then
    echo "Usage: $0 BACKUP_ID RECIPIENT_FINGERPRINT" >&2
    exit 2
fi

BACKUP_ID="$1"

FINGERPRINT="${2^^}"

[[ "$BACKUP_ID" =~ ^aiops-[0-9]{8}T[0-9]{6}Z-[0-9]+$ ]] \
    || fail "Invalid backup identifier"

[[ "$FINGERPRINT" =~ ^[0-9A-F]{40}$ ]] \
    || fail "Invalid GPG fingerprint"

LOCAL_ROOT="${AIOPS_LOCAL_BACKUP_ROOT:-$HOME/.local/share/aiops/m2-backups}"

LOCAL_FINAL="$LOCAL_ROOT/$BACKUP_ID"

STAGING=""

cleanup() {

    local rc=$?

    trap - EXIT

    if [[ -n "$STAGING" && -d "$STAGING" ]]; then
        rm -rf -- "$STAGING"
    fi

    if (( rc != 0 )); then
        log "Replication failed"
    fi

    exit "$rc"
}

trap cleanup EXIT

trap 'exit 130' INT

trap 'exit 143' TERM

for cmd in ssh sha256sum flock mktemp stat; do
    command -v "$cmd" >/dev/null 2>&1 \
        || fail "Missing command: $cmd"
done

install -d -m 700 "$LOCAL_ROOT"

[[ ! -L "$LOCAL_ROOT" ]] \
    || fail "Invalid local storage directory"

[[ "$(stat -c '%a' "$LOCAL_ROOT")" == "700" ]] \
    || fail "Local backup directory must use mode 700"

[[ "$(stat -c '%u' "$LOCAL_ROOT")" == "$(id -u)" ]] \
    || fail "Unexpected local backup directory owner"

exec 9>>"$LOCAL_ROOT/.replication.lock"

flock -n 9 \
    || fail "Another replication is running"

SSH=(
    ssh
    -T
    -o BatchMode=yes
    -o ConnectTimeout=10
    -o ServerAliveInterval=15
    -o ServerAliveCountMax=3
)


# ----------------------------------------------------------
# 1. Create encrypted off-CloudLab copy
# ----------------------------------------------------------

if [[ -d "$LOCAL_FINAL" ]]; then

    log "Existing local encrypted backup found"

    [[ ! -L "$LOCAL_FINAL" ]] \
        || fail "Invalid local backup directory"

    [[ -f "$LOCAL_FINAL/backup.tar.gpg" ]] \
        || fail "Missing local encrypted archive"

    [[ -f "$LOCAL_FINAL/SHA256SUMS" ]] \
        || fail "Missing local checksum"

    [[ -f "$LOCAL_FINAL/recipient.fingerprint" ]] \
        || fail "Missing recipient fingerprint"

    [[ "$(cat "$LOCAL_FINAL/recipient.fingerprint")" \
        == "$FINGERPRINT" ]] \
        || fail "Existing archive uses another recipient"

    (
        cd "$LOCAL_FINAL"

        [[ "$(cat SHA256SUMS)" \
            == "$(sha256sum backup.tar.gpg)" ]]
    ) || fail "Existing local archive is corrupted"

    log "Existing local copy verified"

else

    [[ ! -e "$LOCAL_FINAL" ]] \
        || fail "Local destination already exists"

    STAGING="$(mktemp -d "$LOCAL_ROOT/.pending.XXXXXXXX")"

    log "Verifying and encrypting backup on S1"

    "${SSH[@]}" node-0 \
        "bash -s -- $BACKUP_ID $FINGERPRINT" \
        > "$STAGING/backup.tar.gpg" \
        9>&- <<'REMOTE'
set -Eeuo pipefail

umask 077

BACKUP_ID="$1"
FINGERPRINT="$2"

BACKUP_ROOT="/srv/aiops/m2/backups"

BACKUP_DIR="$BACKUP_ROOT/$BACKUP_ID"

GPG_HOME="$HOME/.config/aiops/m2-backup-public"

VERIFIER="/srv/aiops/m2/project/data/backup/verify_backup.sh"

[[ -d "$GPG_HOME" ]]

"$VERIFIER" "$BACKUP_DIR" >&2

IMPORTED_FINGERPRINT="$(
    gpg --homedir "$GPG_HOME" \
        --batch \
        --with-colons \
        --list-keys "$FINGERPRINT" \
        | awk -F: '$1=="fpr" && !seen++ {print $10}'
)"

[[ "$IMPORTED_FINGERPRINT" == "$FINGERPRINT" ]]

# Encrypt before any backup bytes leave S1.
tar \
    -C "$BACKUP_ROOT" \
    -cf - \
    "$BACKUP_ID" |
gpg \
    --homedir "$GPG_HOME" \
    --batch \
    --no-tty \
    --trust-model always \
    --recipient "$FINGERPRINT" \
    --encrypt \
    --output -
REMOTE

    [[ -s "$STAGING/backup.tar.gpg" ]] \
        || fail "Encrypted archive is empty"

    printf '%s\n' "$FINGERPRINT" \
        > "$STAGING/recipient.fingerprint"

    (
        cd "$STAGING"

        sha256sum backup.tar.gpg > SHA256SUMS

        sha256sum --check SHA256SUMS >&2
    )

    chmod 600 "$STAGING/"*

    chmod 700 "$STAGING"

    [[ ! -e "$LOCAL_FINAL" ]] \
        || fail "Local destination already exists"

    mv -T -- "$STAGING" "$LOCAL_FINAL"

    STAGING=""

    log "Encrypted off-CloudLab copy created"
fi


# ----------------------------------------------------------
# 2. Calculate encrypted archive fingerprint
# ----------------------------------------------------------

DIGEST="$(
    sha256sum "$LOCAL_FINAL/backup.tar.gpg" |
    awk '{print $1}'
)"

[[ "$DIGEST" =~ ^[0-9a-f]{64}$ ]] \
    || fail "Invalid archive checksum"


# ----------------------------------------------------------
# 3. Transfer encrypted archive to S2
# ----------------------------------------------------------

log "Replicating encrypted archive to S2"

REMOTE_SCRIPT="$(cat <<'REMOTE'
set -Eeuo pipefail

umask 077

BACKUP_ID="$1"
EXPECTED_DIGEST="$2"
FINGERPRINT="$3"

ROOT="/srv/aiops/m2-backups"

FINAL="$ROOT/$BACKUP_ID"

install -d -m 700 "$ROOT"

[[ ! -L "$ROOT" ]]

[[ "$(stat -c '%a' "$ROOT")" == "700" ]]

[[ "$(stat -c '%u' "$ROOT")" == "$(id -u)" ]]

exec 9>>"$ROOT/.replication.lock"

flock -n 9

STAGING="$(mktemp -d "$ROOT/.pending.XXXXXXXX")"

cleanup() {
    if [[ -n "$STAGING" && -d "$STAGING" ]]; then
        rm -rf -- "$STAGING"
    fi
}

trap cleanup EXIT

cat > "$STAGING/backup.tar.gpg"

ACTUAL_DIGEST="$(
    sha256sum "$STAGING/backup.tar.gpg" |
    awk '{print $1}'
)"

[[ "$ACTUAL_DIGEST" == "$EXPECTED_DIGEST" ]] \
    || {
        echo "ERROR: S2 archive checksum mismatch" >&2
        exit 1
    }

printf '%s\n' "$FINGERPRINT" \
    > "$STAGING/recipient.fingerprint"

(
    cd "$STAGING"

    sha256sum backup.tar.gpg > SHA256SUMS

    sha256sum --check SHA256SUMS
)

chmod 600 "$STAGING/"*

chmod 700 "$STAGING"

if [[ -d "$FINAL" && ! -L "$FINAL" ]]; then

    EXISTING_DIGEST="$(
        sha256sum "$FINAL/backup.tar.gpg" |
        awk '{print $1}'
    )"

    [[ "$EXISTING_DIGEST" == "$EXPECTED_DIGEST" ]]

    [[ "$(cat "$FINAL/recipient.fingerprint")" \
        == "$FINGERPRINT" ]]

    (
        cd "$FINAL"

        [[ "$(cat SHA256SUMS)" \
            == "$(sha256sum backup.tar.gpg)" ]]
    )

    echo "PASS: Existing S2 copy is identical"

else

    [[ ! -e "$FINAL" ]]

    mv -T -- "$STAGING" "$FINAL"

    STAGING=""

    echo "PASS: Encrypted S2 copy published"
fi

printf 'S2 backup: %s\n' "$FINAL"

printf 'SHA-256: %s\n' "$EXPECTED_DIGEST"
REMOTE
)"

REMOTE_COMMAND="$(printf \
    'bash -c %q -- %q %q %q' \
    "$REMOTE_SCRIPT" \
    "$BACKUP_ID" \
    "$DIGEST" \
    "$FINGERPRINT"
)"

"${SSH[@]}" node-1 "$REMOTE_COMMAND" \
    < "$LOCAL_FINAL/backup.tar.gpg" \
    9>&-


# ----------------------------------------------------------
# 4. Report replication result
# ----------------------------------------------------------

log "Replication completed successfully"

printf '\n'
printf 'Backup ID: %s\n' "$BACKUP_ID"

printf 'Local backup: %s\n' "$LOCAL_FINAL"

printf 'S2 backup: /srv/aiops/m2-backups/%s\n' "$BACKUP_ID"

printf 'SHA-256: %s\n' "$DIGEST"

printf '\nALL BACKUP REPLICATIONS PASSED\n'
