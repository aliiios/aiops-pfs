#!/usr/bin/env bash
set -euo pipefail

PROJECT=/srv/aiops/project
COMPOSE="$PROJECT/infra/compose.traffic.yml"
IMAGE="grafana/k6:1.8.2"

mountpoint -q /srv/aiops

RUN_ID=$(cat /proc/sys/kernel/random/uuid)
# Serialize admission with a maintenance request before creating any evidence.
# Exit75 is an intentional hold, never an interrupted experiment.
/usr/bin/python3 -IB "$PROJECT/lab/k6/maintenance.py" admit --run-id "$RUN_ID" --parent "$$"
RUN_DIR="/srv/aiops/data/runs/$RUN_ID"

# Record the final run status on exit.
finish_run() {
    local rc=$?
    local end elapsed status

    trap - EXIT
    trap '' INT TERM

    if [[ ! -f "$RUN_DIR/run.started.ndjson" ]]; then
        # Preparation never became a canonical experiment: preserve all files and
        # record only control-state recovery, never synthesize run.finished.
        /usr/bin/python3 -IB "$PROJECT/lab/k6/maintenance.py" recover-preparation \
            --run-id "$RUN_ID" --parent "$$" || exit 1
        [[ "$rc" -ne 0 ]] || rc=1
        exit "$rc"
    fi

    end=$(date -u +%Y-%m-%dT%H:%M:%SZ)
    elapsed=$(( $(date +%s) - START_EPOCH ))

    if [[ "$rc" -eq 0 && "$elapsed" -ge 3600 ]]; then
        status="completed"
    else
        status="failed_or_interrupted"

        if [[ "$rc" -eq 0 ]]; then
            rc=1
        fi
    fi

    printf '{"run_id":"%s","end_utc":"%s","duration_s":%s,"status":"%s","exit_code":%s}\n' \
        "$RUN_ID" "$end" "$elapsed" "$status" "$rc" \
        > "$RUN_DIR/run.finished.ndjson.tmp"

    mv "$RUN_DIR/run.finished.ndjson.tmp" \
        "$RUN_DIR/run.finished.ndjson"

    /usr/bin/python3 -IB "$PROJECT/lab/k6/maintenance.py" complete --run-id "$RUN_ID" --parent "$$" || {
        echo "Admission reconciliation required; preserve terminal evidence" >&2
        exit 1
    }
    echo "Cycle $RUN_ID finished: $status"

    exit "$rc"
}

trap finish_run EXIT
trap 'exit 143' TERM
trap 'exit 130' INT

mkdir -p "$RUN_DIR"

# Preserve the configuration used by this run.
cp "$PROJECT/lab/k6/continuous.js" "$RUN_DIR/continuous.js"

AIOPS_TRAFFIC_SCRIPT="$RUN_DIR/continuous.js" \
    docker compose -f "$COMPOSE" config \
    > "$RUN_DIR/compose.resolved.yml"

IMAGE_ID=$(docker image inspect "$IMAGE" --format '{{.Id}}')

SCRIPT_HASH=$(sha256sum "$RUN_DIR/continuous.js" | awk '{print $1}')
COMPOSE_HASH=$(sha256sum "$RUN_DIR/compose.resolved.yml" | awk '{print $1}')

printf '{"scenario":"healthy_variable","duration_s":3600,"image":"%s","image_id":"%s","script_sha256":"%s","compose_sha256":"%s"}\n' \
    "$IMAGE" "$IMAGE_ID" "$SCRIPT_HASH" "$COMPOSE_HASH" \
    > "$RUN_DIR/config.json"

CONFIG_HASH=$(sha256sum "$RUN_DIR/config.json" | awk '{print $1}')

START=$(date -u +%Y-%m-%dT%H:%M:%SZ)
START_EPOCH=$(date +%s)

# Publish startup metadata atomically.
printf '{"run_id":"%s","target_id":"s3.lab-api","scenario":"healthy_variable","start_utc":"%s","status":"running","config_hash":"%s"}\n' \
    "$RUN_ID" "$START" "$CONFIG_HASH" \
    > "$RUN_DIR/run.started.ndjson.tmp"

mv "$RUN_DIR/run.started.ndjson.tmp" \
    "$RUN_DIR/run.started.ndjson"

echo "Starting traffic cycle: $RUN_ID"

docker compose -f "$RUN_DIR/compose.resolved.yml" run \
    --rm --no-deps -T \
    --name aiops-k6-continuous generator \
    > "$RUN_DIR/k6-summary.log" 2>&1
