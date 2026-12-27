#!/usr/bin/env bash

set -Eeuo pipefail

umask 077

# ----------------------------------------------------------
# AIOps M2 - Disposable disk and PostgreSQL failure scenarios
#
# No production containers, databases or volumes are modified.
# ----------------------------------------------------------

DOCKER=(docker)

if [[ "${AIOPS_DOCKER_SUDO:-0}" == "1" ]]; then
    DOCKER=(sudo -n docker)
fi

PYTHON_IMAGE="python:3.12-slim"
POSTGRES_IMAGE="postgres:17"

RUN_ID="$(cat /proc/sys/kernel/random/uuid)"

PREFIX="aiops-m2-scenario-${RUN_ID}"

DISK_CONTAINER="${PREFIX}-disk"
DB_CONTAINER="${PREFIX}-db"
CLIENT_CONTAINER="${PREFIX}-client"

NETWORK="${PREFIX}-network"
VOLUME="${PREFIX}-volume"

LABEL="aiops.m2.scenario=${RUN_ID}"

utc_now() {
    date -u '+%Y-%m-%dT%H:%M:%SZ'
}

log() {
    printf '[%s] %s\n' "$(utc_now)" "$*"
}

fail() {
    log "FAIL: $*" >&2
    exit 1
}

# ----------------------------------------------------------
# Cleanup exclusively disposable resources from this run
# ----------------------------------------------------------

cleanup() {
    local failed=0
    local container

    for container in \
        "$CLIENT_CONTAINER" \
        "$DB_CONTAINER" \
        "$DISK_CONTAINER"
    do
        if "${DOCKER[@]}" container inspect \
            "$container" >/dev/null 2>&1
        then
            "${DOCKER[@]}" container rm -f \
                "$container" >/dev/null || failed=1
        fi
    done

    if "${DOCKER[@]}" network inspect \
        "$NETWORK" >/dev/null 2>&1
    then
        "${DOCKER[@]}" network rm \
            "$NETWORK" >/dev/null || failed=1
    fi

    if "${DOCKER[@]}" volume inspect \
        "$VOLUME" >/dev/null 2>&1
    then
        "${DOCKER[@]}" volume rm \
            "$VOLUME" >/dev/null || failed=1
    fi

    return "$failed"
}

trap 'cleanup || true' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# ----------------------------------------------------------
# 1. Preconditions
# ----------------------------------------------------------

log "Starting disposable failure scenarios"

log "Run ID: $RUN_ID"

log "Host: $(hostname)"

"${DOCKER[@]}" info >/dev/null \
    || fail "Docker unavailable"

"${DOCKER[@]}" image inspect \
    "$PYTHON_IMAGE" >/dev/null 2>&1 \
    || fail "Missing image: $PYTHON_IMAGE"

"${DOCKER[@]}" image inspect \
    "$POSTGRES_IMAGE" >/dev/null 2>&1 \
    || fail "Missing image: $POSTGRES_IMAGE"

log "PASS: Docker and required images available"

# ----------------------------------------------------------
# 2. Disposable disk pressure
# ----------------------------------------------------------

log "SCENARIO 1: Disposable filesystem pressure"

"${DOCKER[@]}" run \
    --rm \
    --interactive \
    --name "$DISK_CONTAINER" \
    --label "$LABEL" \
    --network none \
    --read-only \
    --memory 128m \
    --memory-swap 128m \
    --cpus 0.5 \
    --pids-limit 64 \
    --cap-drop ALL \
    --security-opt no-new-privileges \
    --user 10001:10001 \
    --tmpfs /lab:rw,noexec,nosuid,nodev,size=32m,mode=1777 \
    --entrypoint python \
    "$PYTHON_IMAGE" -B - <<'PYTHON'

import json
import os

from datetime import datetime, timezone
from pathlib import Path


LAB = Path("/lab")

PAYLOAD = LAB / "pressure.bin"

MIB = 1024 * 1024

THRESHOLD = 80.0

MAX_USAGE = 85.0


def filesystem_usage():
    stats = os.statvfs(LAB)

    total = stats.f_blocks * stats.f_frsize

    available = stats.f_bavail * stats.f_frsize

    used = total - available

    return {
        "total_bytes": total,
        "used_bytes": used,
        "available_bytes": available,
        "usage_pct": round(
            100.0 * used / total, 4
        ),
    }


def record(phase):
    result = {
        "scenario": "disposable_disk_pressure",
        "phase": phase,
        "timestamp_utc": (
            datetime.now(timezone.utc).isoformat()
        ),
        **filesystem_usage(),
    }

    print(json.dumps(result), flush=True)

    return result


baseline = record("baseline")

assert baseline["total_bytes"] == 32 * MIB, (
    "Unexpected filesystem capacity"
)

assert baseline["usage_pct"] < THRESHOLD

print("PASS: Disposable filesystem capacity is bounded")


try:

    # 26 MiB / 32 MiB = approximately 81.25%.
    # We intentionally do not fill the filesystem to 100%.

    with PAYLOAD.open("wb") as output:

        chunk = b"x" * MIB

        for _ in range(26):
            output.write(chunk)

        output.flush()

        os.fsync(output.fileno())

    fault = record("fault")

    assert THRESHOLD <= fault["usage_pct"] <= MAX_USAGE, (
        f"Unexpected fault usage: {fault['usage_pct']}"
    )

    print("PASS: Disk pressure threshold exceeded")

    print("PASS: Disk pressure remains below safety limit")

finally:

    PAYLOAD.unlink(missing_ok=True)


recovery = record("recovery")

assert recovery["usage_pct"] < THRESHOLD

assert (
    recovery["used_bytes"] == baseline["used_bytes"]
), "Filesystem space was not recovered"

print("PASS: Filesystem space recovered")

print("DISK SCENARIO PASSED")

PYTHON

log "PASS: Disposable disk scenario completed"

# ----------------------------------------------------------
# 3. Create isolated database resources
# ----------------------------------------------------------

log "SCENARIO 2: Disposable PostgreSQL unavailability"

"${DOCKER[@]}" network create \
    --internal \
    --label "$LABEL" \
    "$NETWORK" >/dev/null

"${DOCKER[@]}" volume create \
    --label "$LABEL" \
    "$VOLUME" >/dev/null

DB_PASSWORD="$(python3 -c \
    'import secrets; print(secrets.token_hex(32))')"

"${DOCKER[@]}" run \
    --detach \
    --name "$DB_CONTAINER" \
    --label "$LABEL" \
    --network "$NETWORK" \
    --network-alias db \
    --restart no \
    --memory 256m \
    --memory-swap 256m \
    --cpus 0.5 \
    --pids-limit 128 \
    --security-opt no-new-privileges \
    --mount \
    "type=volume,source=$VOLUME,target=/var/lib/postgresql/data" \
    -e POSTGRES_DB=m2_scenario \
    -e POSTGRES_USER=m2_test \
    -e "POSTGRES_PASSWORD=$DB_PASSWORD" \
    "$POSTGRES_IMAGE" >/dev/null

"${DOCKER[@]}" run \
    --detach \
    --name "$CLIENT_CONTAINER" \
    --label "$LABEL" \
    --network "$NETWORK" \
    --memory 64m \
    --memory-swap 64m \
    --cpus 0.25 \
    --pids-limit 32 \
    --cap-drop ALL \
    --security-opt no-new-privileges \
    --entrypoint sleep \
    "$POSTGRES_IMAGE" 300 >/dev/null

log "PASS: Disposable database and client created"

# Verify that no PostgreSQL port was published.

PUBLISHED_PORTS="$(
    "${DOCKER[@]}" port "$DB_CONTAINER"
)"

[[ -z "$PUBLISHED_PORTS" ]] \
    || fail "Unexpected published database port"

log "PASS: No PostgreSQL ports published"

# ----------------------------------------------------------
# 4. Database helpers
# ----------------------------------------------------------

query_db() {

    timeout --kill-after=3s 12s \
        "${DOCKER[@]}" exec \
        -e "PGPASSWORD=$DB_PASSWORD" \
        -e PGCONNECT_TIMEOUT=3 \
        "$CLIENT_CONTAINER" \
        psql \
        -X \
        -w \
        -qAt \
        -v ON_ERROR_STOP=1 \
        -h db \
        -U m2_test \
        -d m2_scenario \
        -c "$1"
}

wait_db() {

    local attempt

    for attempt in $(seq 1 20); do

        if [[ "$(query_db 'SELECT 1;' 2>/dev/null)" == "1" ]]; then
            return 0
        fi

        sleep 1
    done

    return 1
}

data_hash() {

    query_db "
        SELECT id, payload
        FROM scenario_data
        ORDER BY id;
    " | sha256sum | awk '{print $1}'
}

wait_db || fail "Disposable PostgreSQL did not become ready"

log "PASS: Disposable PostgreSQL ready"

# ----------------------------------------------------------
# 5. Baseline
# ----------------------------------------------------------

log "PHASE: baseline"

query_db "
    CREATE TABLE scenario_data (
        id INTEGER PRIMARY KEY,
        payload TEXT NOT NULL
    );

    INSERT INTO scenario_data
        (id, payload)
    VALUES
        (1, 'alpha'),
        (2, 'beta'),
        (3, 'gamma');
"

BASELINE_COUNT="$(query_db \
    'SELECT COUNT(*) FROM scenario_data;')"

[[ "$BASELINE_COUNT" == "3" ]] \
    || fail "Unexpected baseline row count"

BASELINE_HASH="$(data_hash)"

log "Baseline rows: $BASELINE_COUNT"

log "Baseline SHA-256: $BASELINE_HASH"

log "PASS: Baseline query successful"

# ----------------------------------------------------------
# 6. Fault
# ----------------------------------------------------------

log "PHASE: fault"

FAULT_STARTED="$(date +%s)"

"${DOCKER[@]}" stop \
    --time 10 \
    "$DB_CONTAINER" >/dev/null

RUNNING="$(
    "${DOCKER[@]}" inspect \
        --format '{{.State.Running}}' \
        "$DB_CONTAINER"
)"

[[ "$RUNNING" == "false" ]] \
    || fail "Disposable PostgreSQL still running"

log "PASS: Disposable PostgreSQL stopped"

ERROR_OUTPUT=""
ERROR_CODE=0

ERROR_OUTPUT="$(
    query_db 'SELECT 1;' 2>&1
)" || ERROR_CODE=$?

[[ "$ERROR_CODE" == "2" ]] \
    || fail "Unexpected PostgreSQL error code: $ERROR_CODE"

log "Expected connection failure: $ERROR_OUTPUT"

log "PASS: Database unavailability detected"

# ----------------------------------------------------------
# 7. Recovery
# ----------------------------------------------------------

log "PHASE: recovery"

"${DOCKER[@]}" start \
    "$DB_CONTAINER" >/dev/null

wait_db || fail "PostgreSQL did not recover"

RECOVERED_AT="$(date +%s)"

RECOVERY_SECONDS=$((RECOVERED_AT - FAULT_STARTED))

RECOVERED_COUNT="$(query_db \
    'SELECT COUNT(*) FROM scenario_data;')"

RECOVERED_HASH="$(data_hash)"

[[ "$RECOVERED_COUNT" == "$BASELINE_COUNT" ]] \
    || fail "Row count mismatch after restart"

[[ "$RECOVERED_HASH" == "$BASELINE_HASH" ]] \
    || fail "Data checksum mismatch after restart"

log "Recovered rows: $RECOVERED_COUNT"

log "Recovered SHA-256: $RECOVERED_HASH"

log "Stop-to-recovery duration: ${RECOVERY_SECONDS}s"

log "PASS: Database connection recovered"

log "PASS: Original row count preserved"

log "PASS: Original data checksum preserved"

log "DATABASE SCENARIO PASSED"

# ----------------------------------------------------------
# 8. Cleanup
# ----------------------------------------------------------

unset DB_PASSWORD

cleanup || fail "Disposable resource cleanup failed"

trap - EXIT

log "PASS: Disposable resources removed"

log "ALL DISPOSABLE FAILURE SCENARIOS PASSED"
