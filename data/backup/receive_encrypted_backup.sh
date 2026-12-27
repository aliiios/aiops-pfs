
#!/usr/bin/env bash
#
# AIOps M2 - Restricted encrypted backup receiver on S2.
# Invoked exclusively by a dedicated SSH forced command.

set -Eeuo pipefail

umask 077

ROOT="/srv/aiops/m2-backups"

MAX_BYTES=1073741824

STAGING=""

fail() {
    echo "ERROR: $*" >&2
    exit 1
}

cleanup() {
    if [[ -n "$STAGING" && -d "$STAGING" ]]; then
        rm -rf -- "$STAGING"
    fi
}

trap cleanup EXIT

# Allow a harmless connectivity test.
if [[ "${SSH_ORIGINAL_COMMAND:-}" == "probe" ]]; then
    echo "PASS: Restricted backup receiver reachable"
    exit 0
fi

read -r ACTION BACKUP_ID DIGEST FINGERPRINT EXTRA \
    <<< "${SSH_ORIGINAL_COMMAND:-}"

[[ "$ACTION" == "receive" && -z "$EXTRA" ]] \
    || fail "Unauthorized command"

[[ "$BACKUP_ID" =~ ^aiops-[0-9]{8}T[0-9]{6}Z-[0-9]+$ ]] \
    || fail "Invalid backup ID"

[[ "$DIGEST" =~ ^[0-9a-f]{64}$ ]] \
    || fail "Invalid SHA-256"

[[ "$FINGERPRINT" =~ ^[0-9A-F]{40}$ ]] \
    || fail "Invalid recipient fingerprint"

install -d -m 700 "$ROOT"

[[ ! -L "$ROOT" ]] \
    || fail "Invalid storage directory"

[[ "$(stat -c '%u' "$ROOT")" == "$(id -u)" ]] \
    || fail "Unexpected storage owner"

[[ "$(stat -c '%a' "$ROOT")" == "700" ]] \
    || fail "Insecure storage permissions"

exec 9>>"$ROOT/.replication.lock"

flock -w 5 9 \
    || fail "Another replication is running"

FINAL="$ROOT/$BACKUP_ID"

STAGING="$(mktemp -d "$ROOT/.pending.XXXXXXXX")"

timeout --kill-after=5s 180 \
    head -c "$((MAX_BYTES + 1))" \
    > "$STAGING/backup.tar.gpg"

SIZE="$(stat -c '%s' "$STAGING/backup.tar.gpg")"

(( SIZE > 0 && SIZE <= MAX_BYTES )) \
    || fail "Invalid archive size"

ACTUAL_DIGEST="$(
    sha256sum "$STAGING/backup.tar.gpg" |
    awk '{print $1}'
)"

[[ "$ACTUAL_DIGEST" == "$DIGEST" ]] \
    || fail "Encrypted archive checksum mismatch"

printf '%s\n' "$FINGERPRINT" \
    > "$STAGING/recipient.fingerprint"

(
    cd "$STAGING"

    sha256sum backup.tar.gpg > SHA256SUMS

    sha256sum --check SHA256SUMS >&2
)

chmod 600 "$STAGING/"*

chmod 700 "$STAGING"

if [[ -d "$FINAL" && ! -L "$FINAL" ]]; then

    for name in backup.tar.gpg SHA256SUMS recipient.fingerprint; do

        [[ -f "$FINAL/$name" && ! -L "$FINAL/$name" ]] \
            || fail "Invalid existing backup file"
    done

    EXISTING_DIGEST="$(
        sha256sum "$FINAL/backup.tar.gpg" |
        awk '{print $1}'
    )"

    [[ "$EXISTING_DIGEST" == "$DIGEST" ]] \
        || fail "Existing backup has a different checksum"

    [[ "$(cat "$FINAL/recipient.fingerprint")" == "$FINGERPRINT" ]] \
        || fail "Existing backup uses a different recipient"

    (
        cd "$FINAL"

        [[ "$(cat SHA256SUMS)" \
            == "$(sha256sum backup.tar.gpg)" ]]
    ) || fail "Existing checksum file mismatch"

    echo "PASS: Existing S2 copy is identical" >&2

else

    [[ ! -e "$FINAL" && ! -L "$FINAL" ]] \
        || fail "Invalid destination"

    mv -T -- "$STAGING" "$FINAL"

    STAGING=""

    echo "PASS: S2 backup published" >&2
fi

printf 'ACK %s %s\n' "$BACKUP_ID" "$DIGEST"
