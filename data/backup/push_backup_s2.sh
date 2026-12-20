
#!/usr/bin/env bash
#
# AIOps M2 - Autonomous encrypted backup replication S1 -> S2.
#
# Usage:
#   push_backup_s2.sh [BACKUP_ID]
#
# Without an argument, replicate the most recent backup.

set -Eeuo pipefail

umask 077

ROOT="/srv/aiops/m2/backups"

CACHE="$ROOT/.encrypted"

CONFIG="$HOME/.config/aiops/m2-replication"

GPG_HOME="$HOME/.config/aiops/m2-backup-public"

SCRIPT_DIR="$(
    cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
    pwd
)"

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
    if [[ -n "$STAGING" && -d "$STAGING" ]]; then
        rm -rf -- "$STAGING"
    fi
}

trap cleanup EXIT

[[ $# -le 1 ]] \
    || fail "Usage: $0 [BACKUP_ID]"

[[ -f "$CONFIG/id_ed25519" ]] \
    || fail "Dedicated SSH key missing"

[[ -f "$CONFIG/known_hosts" ]] \
    || fail "Trusted S2 host key missing"

[[ -f "$CONFIG/recipient.fingerprint" ]] \
    || fail "GPG recipient configuration missing"

FINGERPRINT="$(cat "$CONFIG/recipient.fingerprint")"

[[ "$FINGERPRINT" =~ ^[0-9A-F]{40}$ ]] \
    || fail "Invalid GPG fingerprint"

install -d -m 700 "$CACHE"

[[ ! -L "$CACHE" ]] \
    || fail "Invalid encryption cache"

[[ "$(stat -c '%a' "$CACHE")" == "700" ]] \
    || fail "Insecure cache permissions"

exec 9>>"$CACHE/.push.lock"

flock -n 9 \
    || fail "Another replication is running"

if [[ $# -eq 1 ]]; then

    BACKUP_ID="$1"

else

    BACKUP_ID="$(
        find "$ROOT" \
            -maxdepth 1 \
            -type d \
            -name 'aiops-*' \
            -printf '%f\n' |
        sort |
        tail -n 1
    )"
fi

[[ "$BACKUP_ID" =~ ^aiops-[0-9]{8}T[0-9]{6}Z-[0-9]+$ ]] \
    || fail "Invalid backup identifier"

BACKUP_DIR="$ROOT/$BACKUP_ID"

FINAL="$CACHE/$BACKUP_ID"

log "Replicating backup $BACKUP_ID"


# ----------------------------------------------------------
# 1. Encrypt the backup once
# ----------------------------------------------------------

if [[ ! -d "$FINAL" ]]; then

    # Prevent concurrent retention or backup publication
    # while the source archive is being read.
    exec 8>>"$ROOT/.backup.lock"

    flock -s -w 30 8 \
        || fail "Backup source lock unavailable"

    "$SCRIPT_DIR/verify_backup.sh" "$BACKUP_DIR" >&2

    IMPORTED_FINGERPRINT="$(
        gpg --homedir "$GPG_HOME" \
            --batch \
            --with-colons \
            --list-keys "$FINGERPRINT" |
        awk -F: '$1=="fpr" && !seen++ {print $10}'
    )"

    [[ "$IMPORTED_FINGERPRINT" == "$FINGERPRINT" ]] \
        || fail "Unexpected GPG recipient"

    STAGING="$(mktemp -d "$CACHE/.pending.XXXXXXXX")"

    log "Encrypting PostgreSQL backup"

    tar \
        -C "$ROOT" \
        -cf - \
        "$BACKUP_ID" |
    gpg \
        --homedir "$GPG_HOME" \
        --batch \
        --no-tty \
        --trust-model always \
        --recipient "$FINGERPRINT" \
        --encrypt \
        --output - \
        > "$STAGING/backup.tar.gpg"

    [[ -s "$STAGING/backup.tar.gpg" ]] \
        || fail "Empty encrypted archive"

    printf '%s\n' "$FINGERPRINT" \
        > "$STAGING/recipient.fingerprint"

    (
        cd "$STAGING"

        sha256sum backup.tar.gpg > SHA256SUMS

        sha256sum --check SHA256SUMS >&2
    )

    chmod 600 "$STAGING/"*

    chmod 700 "$STAGING"

    [[ ! -e "$FINAL" ]] \
        || fail "Cache destination already exists"

    mv -T -- "$STAGING" "$FINAL"

    STAGING=""

    flock -u 8

    exec 8>&-

else

    log "Reusing existing encrypted archive"
fi


# ----------------------------------------------------------
# 2. Verify the cached encrypted archive
# ----------------------------------------------------------

[[ ! -L "$FINAL" ]] \
    || fail "Invalid encrypted backup directory"

[[ "$(cat "$FINAL/recipient.fingerprint")" == "$FINGERPRINT" ]] \
    || fail "Encrypted archive recipient mismatch"

(
    cd "$FINAL"

    [[ "$(cat SHA256SUMS)" \
        == "$(sha256sum backup.tar.gpg)" ]]
) || fail "Encrypted archive checksum mismatch"

DIGEST="$(
    sha256sum "$FINAL/backup.tar.gpg" |
    awk '{print $1}'
)"

[[ "$DIGEST" =~ ^[0-9a-f]{64}$ ]] \
    || fail "Invalid archive checksum"


# ----------------------------------------------------------
# 3. Send encrypted archive to S2
# ----------------------------------------------------------

log "Sending encrypted archive to S2"

ACK="$(
    timeout --kill-after=10s 240 \
        ssh \
        -T \
        -b 10.10.1.1 \
        -i "$CONFIG/id_ed25519" \
        -o IdentitiesOnly=yes \
        -o BatchMode=yes \
        -o StrictHostKeyChecking=yes \
        -o UserKnownHostsFile="$CONFIG/known_hosts" \
        -o ConnectTimeout=10 \
        -o ServerAliveInterval=15 \
        -o ServerAliveCountMax=3 \
        rssp@10.10.1.2 \
        "receive $BACKUP_ID $DIGEST $FINGERPRINT" \
        < "$FINAL/backup.tar.gpg" \
        9>&-
)"

[[ "$ACK" == "ACK $BACKUP_ID $DIGEST" ]] \
    || fail "Invalid S2 acknowledgement"


# ----------------------------------------------------------
# 4. Record confirmed S2 replication
# ----------------------------------------------------------

printf '%s\n' "$ACK" \
    > "$FINAL/S2_RECEIPT.tmp"

mv -T \
    "$FINAL/S2_RECEIPT.tmp" \
    "$FINAL/S2_RECEIPT"

log "PASS: S2 replication acknowledged"

printf '%s\n' "$ACK"

printf 'AUTONOMOUS S2 REPLICATION PASSED\n'
