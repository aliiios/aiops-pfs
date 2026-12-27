
#!/usr/bin/env bash
#
# AIOps M2 - Conservative S1 backup retention.
#
# Default: dry-run.
#
# Apply mode requires verified replication evidence on stdin:
# BACKUP_ID SHA256 RECIPIENT_FINGERPRINT

set -Eeuo pipefail

umask 077

ROOT="${AIOPS_BACKUP_ROOT:-/srv/aiops/m2/backups}"

CACHE="$ROOT/.encrypted"

KEEP_DAYS="${AIOPS_RETENTION_KEEP_DAYS:-7}"

KEEP_MIN="${AIOPS_RETENTION_KEEP_MIN:-48}"

SCRIPT_DIR="$(
    cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
    pwd
)"

VERIFIER="$SCRIPT_DIR/verify_backup.sh"

MODE="dry-run"

log() {
    printf '[%s] %s\n' \
        "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" \
        "$*" >&2
}

fail() {
    log "ERROR: $*"
    exit 1
}

if [[ $# -gt 1 ]]; then
    fail "Usage: $0 [--dry-run|--apply]"
fi

case "${1:---dry-run}" in

    --dry-run)
        MODE="dry-run"
        ;;

    --apply)
        MODE="apply"
        ;;

    *)
        fail "Usage: $0 [--dry-run|--apply]"
        ;;
esac

[[ "$KEEP_DAYS" =~ ^[1-9][0-9]*$ ]] \
    || fail "Invalid retention duration"

[[ "$KEEP_MIN" =~ ^[1-9][0-9]*$ ]] \
    || fail "Invalid minimum backup count"

[[ -d "$ROOT" && ! -L "$ROOT" ]] \
    || fail "Invalid backup root"

[[ "$(stat -c '%a' "$ROOT")" == "700" ]] \
    || fail "Insecure backup root permissions"

[[ "$(stat -c '%u' "$ROOT")" == "$(id -u)" ]] \
    || fail "Unexpected backup root owner"

[[ -x "$VERIFIER" ]] \
    || fail "Backup verifier unavailable"

if [[ ! -d "$CACHE" ]]; then
    log "No encrypted replication cache; nothing to remove"
    exit 0
fi

[[ ! -L "$CACHE" ]] \
    || fail "Invalid encryption cache"


# ----------------------------------------------------------
# 1. Read confirmed replication evidence
# ----------------------------------------------------------

declare -A PROOFS=()

if [[ "$MODE" == "apply" ]]; then

    while read -r ID DIGEST FINGERPRINT EXTRA; do

        [[ -n "$ID" ]] || continue

        [[ "$ID" =~ ^aiops-[0-9]{8}T[0-9]{6}Z-[0-9]+$ ]] \
            || fail "Invalid proof backup ID"

        [[ "$DIGEST" =~ ^[0-9a-f]{64}$ ]] \
            || fail "Invalid proof checksum"

        [[ "$FINGERPRINT" =~ ^[0-9A-F]{40}$ ]] \
            || fail "Invalid proof recipient fingerprint"

        [[ -z "$EXTRA" ]] \
            || fail "Unexpected proof fields"

        [[ ! -v "PROOFS[$ID]" ]] \
            || fail "Duplicate proof for $ID"

        PROOFS["$ID"]="$DIGEST $FINGERPRINT"

    done

    if (( ${#PROOFS[@]} == 0 )); then

        log "No confirmed replication evidence"

        exit 0
    fi
fi


# ----------------------------------------------------------
# 2. Acquire locks in the same order as replication
# ----------------------------------------------------------

exec 9>>"$CACHE/.push.lock"

flock -w 10 9 \
    || fail "Replication lock unavailable"

exec 8>>"$ROOT/.backup.lock"

flock -w 10 8 \
    || fail "Backup lock unavailable"


# ----------------------------------------------------------
# 3. List published backups, newest first
# ----------------------------------------------------------

LIST="$(
    find "$ROOT" \
        -maxdepth 1 \
        -type d \
        -name 'aiops-*' \
        -printf '%f\n' |
    LC_ALL=C sort -r
)"

if [[ -z "$LIST" ]]; then

    log "No backups found"

    exit 0
fi

BACKUPS=()

while IFS= read -r ID; do

    if [[ "$ID" =~ ^aiops-[0-9]{8}T[0-9]{6}Z-[0-9]+$ ]]; then

        BACKUPS+=("$ID")
    fi

done <<< "$LIST"

TOTAL="${#BACKUPS[@]}"

NOW="$(date -u +%s)"

CUTOFF="$((NOW - KEEP_DAYS * 86400))"

CANDIDATES=0

REMOVED=0

log "Retention mode: $MODE"

log "Retention days: $KEEP_DAYS"

log "Minimum retained backups: $KEEP_MIN"

log "Published backups: $TOTAL"


# ----------------------------------------------------------
# 4. Find eligible backups
# ----------------------------------------------------------

for (( INDEX=0; INDEX<TOTAL; INDEX++ )); do

    ID="${BACKUPS[$INDEX]}"

    SOURCE="$ROOT/$ID"

    ENCRYPTED="$CACHE/$ID"

    # Always retain the newest KEEP_MIN backups.
    if (( INDEX < KEEP_MIN )); then

        log "KEEP: $ID (minimum retained count)"

        continue
    fi

    TIMESTAMP="${ID:6:4}-${ID:10:2}-${ID:12:2}T${ID:15:2}:${ID:17:2}:${ID:19:2}Z"

    if ! CREATED="$(
        date -u -d "$TIMESTAMP" +%s
    )"; then

        log "KEEP: $ID (invalid timestamp)"

        continue
    fi

    if (( CREATED >= CUTOFF )); then

        log "KEEP: $ID (within retention period)"

        continue
    fi

    if [[ ! -d "$ENCRYPTED" || -L "$ENCRYPTED" ]]; then

        log "KEEP: $ID (missing encrypted copy)"

        continue
    fi

    VALID_FILES=1

    for name in \
        backup.tar.gpg \
        SHA256SUMS \
        recipient.fingerprint \
        S2_RECEIPT
    do

        if [[ ! -f "$ENCRYPTED/$name" \
            || -L "$ENCRYPTED/$name" ]]; then

            VALID_FILES=0

            break
        fi

    done

    if (( VALID_FILES == 0 )); then

        log "KEEP: $ID (incomplete replication evidence)"

        continue
    fi

    if [[ "$(
        find "$ENCRYPTED" \
            -mindepth 1 \
            -maxdepth 1 \
            -printf '.' |
        wc -c
    )" != "4" ]]; then

        log "KEEP: $ID (unexpected cache contents)"

        continue
    fi

    DIGEST="$(
        sha256sum "$ENCRYPTED/backup.tar.gpg" |
        awk '{print $1}'
    )"

    FINGERPRINT="$(
        cat "$ENCRYPTED/recipient.fingerprint"
    )"

    if [[ ! "$DIGEST" =~ ^[0-9a-f]{64}$ \
        || ! "$FINGERPRINT" =~ ^[0-9A-F]{40}$ ]]; then

        log "KEEP: $ID (invalid encrypted metadata)"

        continue
    fi

    if [[ "$(cat "$ENCRYPTED/SHA256SUMS")" \
        != "$DIGEST  backup.tar.gpg" ]]; then

        log "KEEP: $ID (encrypted checksum mismatch)"

        continue
    fi

    if [[ "$(cat "$ENCRYPTED/S2_RECEIPT")" \
        != "ACK $ID $DIGEST" ]]; then

        log "KEEP: $ID (S2 acknowledgement mismatch)"

        continue
    fi

    if ! "$VERIFIER" "$SOURCE" >/dev/null; then

        log "KEEP: $ID (source verification failed)"

        continue
    fi

    CANDIDATES="$((CANDIDATES + 1))"


    # ------------------------------------------------------
    # 5. Dry-run: output candidate metadata
    # ------------------------------------------------------

    if [[ "$MODE" == "dry-run" ]]; then

        printf 'CANDIDATE %s %s %s\n' \
            "$ID" \
            "$DIGEST" \
            "$FINGERPRINT"

        continue
    fi


    # ------------------------------------------------------
    # 6. Apply only with confirmed S2 and offsite copies
    # ------------------------------------------------------

    if [[ "${PROOFS[$ID]:-}" \
        != "$DIGEST $FINGERPRINT" ]]; then

        log "KEEP: $ID (no matching offsite proof)"

        continue
    fi

    # Move expired backups outside the published namespace
    # before deleting them.
    TRASH="$(mktemp -d "$ROOT/.retired.XXXXXXXX")"

    mv -T -- "$SOURCE" "$TRASH/source"

    if ! mv -T -- "$ENCRYPTED" "$TRASH/encrypted"; then

        mv -T -- "$TRASH/source" "$SOURCE"

        rmdir -- "$TRASH"

        fail "Could not retire encrypted backup $ID"
    fi

    # Delete only the dedicated retirement directory.
    rm -rf --one-file-system -- "$TRASH"

    REMOVED="$((REMOVED + 1))"

    log "REMOVED: $ID"

done


# ----------------------------------------------------------
# 7. Final report
# ----------------------------------------------------------

log "Retention completed"

log "Eligible candidates: $CANDIDATES"

log "Removed backups: $REMOVED"

log "Remaining published backups: $((TOTAL - REMOVED))"
