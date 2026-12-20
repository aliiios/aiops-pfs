
#!/usr/bin/env bash
#
# AIOps M2 - Retrieve encrypted backups from S2
# to protected off-CloudLab storage.
#
# Usage:
#   pull_backup_offsite.sh [BACKUP_ID]
#
# Without an argument, retrieves the latest S2 backup.

set -Eeuo pipefail

umask 077

LOCAL_ROOT="${AIOPS_LOCAL_BACKUP_ROOT:-$HOME/.local/share/aiops/m2-backups}"

CONFIG="$HOME/.config/aiops/m2-offsite"

REMOTE_ROOT="/srv/aiops/m2-backups"

STAGING=""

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

    if [[ -n "$STAGING" && -d "$STAGING" ]]; then
        rm -rf -- "$STAGING"
    fi

    if (( rc != 0 )); then
        log "Offsite replication failed"
    fi

    exit "$rc"
}

trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

[[ $# -le 1 ]] \
    || fail "Usage: $0 [BACKUP_ID]"

for cmd in \
    ssh sha256sum flock mktemp \
    stat timeout awk
do
    command -v "$cmd" >/dev/null 2>&1 \
        || fail "Missing command: $cmd"
done

[[ -f "$CONFIG/recipient.fingerprint" ]] \
    || fail "Expected recipient fingerprint not configured"

EXPECTED_FINGERPRINT="$(
    cat "$CONFIG/recipient.fingerprint"
)"

[[ "$EXPECTED_FINGERPRINT" =~ ^[0-9A-F]{40}$ ]] \
    || fail "Invalid configured GPG fingerprint"

install -d -m 700 "$LOCAL_ROOT"

[[ ! -L "$LOCAL_ROOT" ]] \
    || fail "Invalid local storage directory"

[[ "$(stat -c '%a' "$LOCAL_ROOT")" == "700" ]] \
    || fail "Insecure local storage permissions"

[[ "$(stat -c '%u' "$LOCAL_ROOT")" == "$(id -u)" ]] \
    || fail "Unexpected local storage owner"

exec 9>>"$LOCAL_ROOT/.replication.lock"

flock -n 9 \
    || fail "Another replication is running"

SSH=(
    timeout --kill-after=10s 300
    ssh
    -T
    -o BatchMode=yes
    -o StrictHostKeyChecking=yes
    -o ConnectTimeout=10
    -o ServerAliveInterval=15
    -o ServerAliveCountMax=3
)


# ----------------------------------------------------------
# 1. Select the S2 backup
# ----------------------------------------------------------

if [[ $# -eq 1 ]]; then

    BACKUP_ID="$1"

else

    log "Finding latest encrypted S2 backup"

    BACKUP_ID="$(
        "${SSH[@]}" node-1 \
            'find /srv/aiops/m2-backups \
                -maxdepth 1 \
                -type d \
                -name "aiops-*" \
                -printf "%f\n" |
             sort |
             tail -n 1' \
            </dev/null 9>&-
    )"
fi

[[ "$BACKUP_ID" =~ ^aiops-[0-9]{8}T[0-9]{6}Z-[0-9]+$ ]] \
    || fail "Invalid or unavailable backup identifier"

FINAL="$LOCAL_ROOT/$BACKUP_ID"

log "Selected backup: $BACKUP_ID"


# ----------------------------------------------------------
# 2. Verify S2 archive and obtain trusted metadata
# ----------------------------------------------------------

REMOTE_METADATA="$(
    "${SSH[@]}" node-1 \
        "bash -s -- $BACKUP_ID" \
        9>&- <<'REMOTE'
set -Eeuo pipefail

BACKUP_ID="$1"

ROOT="/srv/aiops/m2-backups"

DIR="$ROOT/$BACKUP_ID"

[[ "$BACKUP_ID" =~ ^aiops-[0-9]{8}T[0-9]{6}Z-[0-9]+$ ]]

[[ -d "$DIR" && ! -L "$DIR" ]]

cd "$DIR"

for name in \
    backup.tar.gpg \
    SHA256SUMS \
    recipient.fingerprint
do

    [[ -f "$name" && ! -L "$name" ]]

    [[ -s "$name" ]]
done

ACTUAL="$(sha256sum backup.tar.gpg)"

[[ "$(cat SHA256SUMS)" == "$ACTUAL" ]]

DIGEST="${ACTUAL%% *}"

FINGERPRINT="$(cat recipient.fingerprint)"

[[ "$DIGEST" =~ ^[0-9a-f]{64}$ ]]

[[ "$FINGERPRINT" =~ ^[0-9A-F]{40}$ ]]

printf '%s %s\n' "$DIGEST" "$FINGERPRINT"
REMOTE
)"

read -r EXPECTED_DIGEST FINGERPRINT EXTRA \
    <<< "$REMOTE_METADATA"

[[ "$EXPECTED_DIGEST" =~ ^[0-9a-f]{64}$ ]] \
    || fail "Invalid S2 checksum"

[[ "$FINGERPRINT" == "$EXPECTED_FINGERPRINT" ]] \
    || fail "Unexpected encryption recipient"

[[ -z "$EXTRA" ]] \
    || fail "Unexpected S2 metadata"

log "PASS: S2 archive metadata verified"


# ----------------------------------------------------------
# 3. Check existing offsite copy
# ----------------------------------------------------------

if [[ -e "$FINAL" || -L "$FINAL" ]]; then

    [[ -d "$FINAL" && ! -L "$FINAL" ]] \
        || fail "Invalid existing offsite directory"

    for name in \
        backup.tar.gpg \
        SHA256SUMS \
        recipient.fingerprint
    do

        [[ -f "$FINAL/$name" && ! -L "$FINAL/$name" ]] \
            || fail "Missing or invalid existing file: $name"
    done

    LOCAL_DIGEST="$(
        sha256sum "$FINAL/backup.tar.gpg" |
        awk '{print $1}'
    )"

    [[ "$LOCAL_DIGEST" == "$EXPECTED_DIGEST" ]] \
        || fail "Existing local copy differs from S2"

    [[ "$(cat "$FINAL/recipient.fingerprint")" \
        == "$EXPECTED_FINGERPRINT" ]] \
        || fail "Existing recipient mismatch"

    (
        cd "$FINAL"

        [[ "$(cat SHA256SUMS)" \
            == "$(sha256sum backup.tar.gpg)" ]]
    ) || fail "Existing local checksum mismatch"

    log "PASS: Existing offsite copy is identical"

    printf 'ALREADY REPLICATED: %s\n' "$FINAL"

    exit 0
fi


# ----------------------------------------------------------
# 4. Retrieve encrypted archive
# ----------------------------------------------------------

STAGING="$(mktemp -d "$LOCAL_ROOT/.pending.XXXXXXXX")"

log "Downloading encrypted archive from S2"

"${SSH[@]}" node-1 \
    "cat -- $REMOTE_ROOT/$BACKUP_ID/backup.tar.gpg" \
    </dev/null \
    > "$STAGING/backup.tar.gpg" \
    9>&-

[[ -s "$STAGING/backup.tar.gpg" ]] \
    || fail "Downloaded archive is empty"

ACTUAL_DIGEST="$(
    sha256sum "$STAGING/backup.tar.gpg" |
    awk '{print $1}'
)"

[[ "$ACTUAL_DIGEST" == "$EXPECTED_DIGEST" ]] \
    || fail "Downloaded archive checksum mismatch"

printf '%s\n' "$FINGERPRINT" \
    > "$STAGING/recipient.fingerprint"

(
    cd "$STAGING"

    sha256sum backup.tar.gpg > SHA256SUMS

    sha256sum --check SHA256SUMS
)

chmod 600 "$STAGING/"*

chmod 700 "$STAGING"

[[ ! -e "$FINAL" && ! -L "$FINAL" ]] \
    || fail "Offsite destination already exists"

mv -T -- "$STAGING" "$FINAL"

STAGING=""

log "PASS: Encrypted offsite backup published"

printf '\n'

printf 'Backup ID: %s\n' "$BACKUP_ID"

printf 'Offsite location: %s\n' "$FINAL"

printf 'SHA-256: %s\n' "$EXPECTED_DIGEST"

printf '\nOFFSITE REPLICATION PASSED\n'
