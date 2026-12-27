

#!/usr/bin/env bash
#
# AIOps M2 - Coordinated backup retention.
#
# Run on the personal workstation.
#
# Default: dry-run.

set -Eeuo pipefail

umask 077

LOCAL_ROOT="${AIOPS_LOCAL_BACKUP_ROOT:-$HOME/.local/share/aiops/m2-backups}"

MODE="${1:---dry-run}"

case "$MODE" in

    --dry-run|--apply)
        ;;

    *)
        echo "Usage: $0 [--dry-run|--apply]" >&2
        exit 2
        ;;
esac

[[ $# -le 1 ]] || exit 2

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

REMOTE_SCRIPT="/srv/aiops/m2/project/data/backup/retention.sh"

PROOFS=()

log() {
    printf '[%s] %s\n' \
        "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" \
        "$*" >&2
}


# ----------------------------------------------------------
# 1. Retrieve S1 retention candidates
# ----------------------------------------------------------

log "Requesting S1 retention dry-run"

PLAN="$(
    "${SSH[@]}" node-0 \
        "bash $REMOTE_SCRIPT --dry-run" \
        </dev/null
)"

if [[ -z "$PLAN" ]]; then

    log "No expired eligible backups"

    exit 0
fi


# ----------------------------------------------------------
# 2. Verify each local and S2 replica
# ----------------------------------------------------------

while read -r ACTION ID DIGEST FINGERPRINT EXTRA; do

    [[ "$ACTION" == "CANDIDATE" ]] \
        || exit 1

    [[ "$ID" =~ ^aiops-[0-9]{8}T[0-9]{6}Z-[0-9]+$ ]] \
        || exit 1

    [[ "$DIGEST" =~ ^[0-9a-f]{64}$ ]] \
        || exit 1

    [[ "$FINGERPRINT" =~ ^[0-9A-F]{40}$ ]] \
        || exit 1

    [[ -z "$EXTRA" ]] \
        || exit 1

    LOCAL="$LOCAL_ROOT/$ID"

    if [[ ! -d "$LOCAL" || -L "$LOCAL" ]]; then

        log "KEEP: $ID (offsite copy missing)"

        continue
    fi

    if [[ ! -f "$LOCAL/backup.tar.gpg" \
        || -L "$LOCAL/backup.tar.gpg" \
        || ! -f "$LOCAL/SHA256SUMS" \
        || ! -f "$LOCAL/recipient.fingerprint" ]]; then

        log "KEEP: $ID (offsite copy incomplete)"

        continue
    fi

    LOCAL_DIGEST="$(
        sha256sum "$LOCAL/backup.tar.gpg" |
        awk '{print $1}'
    )"

    if [[ "$LOCAL_DIGEST" != "$DIGEST" \
        || "$(cat "$LOCAL/SHA256SUMS")" != "$DIGEST  backup.tar.gpg" \
        || "$(cat "$LOCAL/recipient.fingerprint")" != "$FINGERPRINT" ]]; then

        log "KEEP: $ID (offsite metadata mismatch)"

        continue
    fi

    if ! REMOTE_METADATA="$(
        "${SSH[@]}" node-1 \
            "bash -s -- $ID" <<'REMOTE'
set -Eeuo pipefail

ID="$1"

[[ "$ID" =~ ^aiops-[0-9]{8}T[0-9]{6}Z-[0-9]+$ ]]

DIR="/srv/aiops/m2-backups/$ID"

[[ -d "$DIR" && ! -L "$DIR" ]]

cd "$DIR"

for name in \
    backup.tar.gpg \
    SHA256SUMS \
    recipient.fingerprint
do

    [[ -f "$name" && ! -L "$name" ]]

done

CHECKSUM="$(sha256sum backup.tar.gpg)"

[[ "$(cat SHA256SUMS)" == "$CHECKSUM" ]]

printf '%s %s\n' \
    "${CHECKSUM%% *}" \
    "$(cat recipient.fingerprint)"
REMOTE
    )"; then

        log "KEEP: $ID (S2 verification failed)"

        continue
    fi

    if [[ "$REMOTE_METADATA" != "$DIGEST $FINGERPRINT" ]]; then

        log "KEEP: $ID (S2 replica mismatch)"

        continue
    fi

    PROOFS+=("$ID $DIGEST $FINGERPRINT")

    log "PASS: S1, S2 and offsite checksums match for $ID"

    printf 'ELIGIBLE: %s\n' "$ID"

done <<< "$PLAN"


# ----------------------------------------------------------
# 3. Report or perform retention
# ----------------------------------------------------------

if (( ${#PROOFS[@]} == 0 )); then

    log "No backups have sufficient retention evidence"

    exit 0
fi

log "Confirmed eligible backups: ${#PROOFS[@]}"

if [[ "$MODE" == "--dry-run" ]]; then

    log "DRY RUN: no backups removed"

    exit 0
fi

log "Applying verified S1 retention"

printf '%s\n' "${PROOFS[@]}" |
"${SSH[@]}" node-0 \
    "bash $REMOTE_SCRIPT --apply"

log "RETENTION COMPLETED"
