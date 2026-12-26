#!/usr/bin/env bash
set -euo pipefail

APP="aiops-s3-lab-api-1"
IMAGE="grafana/k6:1.8.2"
NETWORK="aiops-s3_default"

BASELINE_SECONDS=300
FAULT_SECONDS=300
RECOVERY_SECONDS=300

# Allow execution only on the lab server.
if [[ "$(hostname -s)" != "node2" ]]; then
    echo "ERROR: This scenario is restricted to node2"
    exit 1
fi

# Require persistent SSD storage.
mountpoint -q /srv/aiops

# Prevent concurrent failure scenarios.
exec 9>/run/lock/aiops-lab-scenario.lock
flock -n 9 || {
    echo "ERROR: Another scenario is running"
    exit 1
}

# Verify application state and resource limits.
STATE=$(docker inspect \
    --format '{{.State.Running}} {{.HostConfig.NanoCpus}} {{.HostConfig.Memory}}' \
    "$APP")

if [[ "$STATE" != "true 1000000000 268435456" ]]; then
    echo "ERROR: Unexpected application state or resource limits"
    exit 1
fi

docker image inspect "$IMAGE" >/dev/null
docker network inspect "$NETWORK" >/dev/null

systemctl is-active --quiet aiops-traffic.service
curl -fsS --max-time 5 http://10.10.1.3:8081/health

echo "Preflight checks passed"


TARGET_ID="s3.lab-api"
SCENARIO="cpu_pressure"

RUN_ID=$(cat /proc/sys/kernel/random/uuid)
RUN_DIR="/srv/aiops/data/runs/$RUN_ID"

mkdir -p "$RUN_DIR"

utc_now() {
    date -u +%Y-%m-%dT%H:%M:%SZ
}

record_event() {
    printf '{"run_id":"%s","event":"%s","timestamp_utc":"%s"}\n' \
        "$RUN_ID" "$1" "$(utc_now)" \
        >> "$RUN_DIR/timeline.ndjson"
}

# Preserve the scripts used by this experiment.
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

STRESS_SCRIPT="$RUN_DIR/cpu_pressure.py"
K6_SCRIPT="$RUN_DIR/experiment.js"

cp "$SCRIPT_DIR/cpu_pressure.py" "$STRESS_SCRIPT"
cp "$SCRIPT_DIR/../k6/experiment.js" "$K6_SCRIPT"

TRAFFIC_SECONDS=$(( BASELINE_SECONDS + FAULT_SECONDS + RECOVERY_SECONDS + 60 ))

IMAGE_ID=$(docker image inspect "$IMAGE" --format '{{.Id}}')
APP_IMAGE_ID=$(docker inspect --format '{{.Image}}' "$APP")

STRESS_HASH=$(sha256sum "$STRESS_SCRIPT" | awk '{print $1}')
K6_HASH=$(sha256sum "$K6_SCRIPT" | awk '{print $1}')

# Record experiment parameters and script fingerprints.
printf '{"baseline_s":%s,"fault_s":%s,"recovery_s":%s,"cpu_limit":1,"memory_limit":"256m","rate":2,"traffic_duration_s":%s,"k6_cpu_limit":0.5,"k6_memory_limit":"256m","network":"%s","k6_image":"%s","k6_image_id":"%s","app_image_id":"%s","stress_script_sha256":"%s","traffic_script_sha256":"%s"}\n' \
    "$BASELINE_SECONDS" "$FAULT_SECONDS" "$RECOVERY_SECONDS" \
    "$TRAFFIC_SECONDS" "$NETWORK" "$IMAGE" "$IMAGE_ID" \
    "$APP_IMAGE_ID" "$STRESS_HASH" "$K6_HASH" \
    > "$RUN_DIR/config.json"

CONFIG_HASH=$(sha256sum "$RUN_DIR/config.json" | awk '{print $1}')

TRAFFIC_CONTAINER="aiops-k6-experiment-$RUN_ID"
GENERATOR_PAUSED=0
FAULT_PENDING=0
PHASES_COMPLETED=0
START_EPOCH=$(date +%s)

cleanup() {
    local exit_code=$?
    local safe_to_resume=1

    trap - EXIT
    trap '' INT TERM
    set +e

    # No experiment was published if startup metadata is missing.
    if [[ ! -f "$RUN_DIR/run.started.ndjson" ]]; then
        exit "$exit_code"
    fi

    record_event "cleanup_started"

    # Ensure interrupted CPU pressure cannot affect healthy data.
    if (( FAULT_PENDING )); then
        if docker restart --timeout 10 "$APP"; then
            record_event "lab_container_restarted"
        else
            safe_to_resume=0
            exit_code=1
        fi
    fi

    # Collect experiment logs and remove its container.
    local containers

    if containers=$(docker ps -a --format '{{.Names}}'); then
        if grep -Fxq "$TRAFFIC_CONTAINER" <<< "$containers"; then
            docker logs "$TRAFFIC_CONTAINER" > "$RUN_DIR/k6-summary.log" 2>&1 || exit_code=1

            if ! docker rm -f "$TRAFFIC_CONTAINER"; then
                safe_to_resume=0
                exit_code=1
            fi
        elif (( PHASES_COMPLETED )); then
            exit_code=1
        fi
    else
        safe_to_resume=0
        exit_code=1
    fi

    # Never resume healthy collection after unsuccessful cleanup.
    if (( GENERATOR_PAUSED )); then
        if (( safe_to_resume )) &&
            curl -fsS --retry 12 --retry-connrefused \
                --retry-delay 5 --max-time 5 \
                http://10.10.1.3:8081/health &&
            systemctl start aiops-traffic.service &&
            systemctl is-active --quiet aiops-traffic.service; then

            record_event "healthy_generator_resumed"
        else
            record_event "healthy_generator_resume_failed"
            exit_code=1
        fi
    fi

    record_event "cleanup_finished" || exit_code=1

    local status="failed_or_interrupted"

    if (( PHASES_COMPLETED && exit_code == 0 )); then
        status="completed"
    fi

    if ! printf '{"run_id":"%s","end_utc":"%s","duration_s":%s,"status":"%s","exit_code":%s}\n' \
        "$RUN_ID" "$(utc_now)" "$(( $(date +%s) - START_EPOCH ))" \
        "$status" "$exit_code" \
        > "$RUN_DIR/run.finished.ndjson.tmp" ||
        ! mv "$RUN_DIR/run.finished.ndjson.tmp" \
             "$RUN_DIR/run.finished.ndjson"; then

        echo "ERROR: Failed to publish finishing metadata" >&2
        exit 1
    fi

    echo "Experiment $RUN_ID finished: $status"

    exit "$exit_code"
}

trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM


# Publish startup metadata atomically after installing cleanup traps.
printf '{"run_id":"%s","target_id":"%s","scenario":"%s","start_utc":"%s","status":"running","config_hash":"%s"}\n' \
    "$RUN_ID" "$TARGET_ID" "$SCENARIO" "$(utc_now)" "$CONFIG_HASH" \
    > "$RUN_DIR/run.started.ndjson.tmp"

mv "$RUN_DIR/run.started.ndjson.tmp" \
    "$RUN_DIR/run.started.ndjson"

record_event "preflight_passed"

echo "Experiment ID: $RUN_ID"

# Pause continuous healthy traffic.
GENERATOR_PAUSED=1
systemctl stop aiops-traffic.service

RUNNING_CONTAINERS=$(docker ps --format '{{.Names}}')

if grep -Fxq "aiops-k6-continuous" <<< "$RUNNING_CONTAINERS"; then
    echo "ERROR: Healthy generator is still running"
    exit 1
fi

record_event "healthy_generator_paused"

# Start dedicated experiment traffic.
docker run -d \
    --pull=never \
    --name "$TRAFFIC_CONTAINER" \
    --network "$NETWORK" \
    --cpus 0.5 \
    --memory 256m \
    --cap-drop ALL \
    --security-opt no-new-privileges:true \
    -v "$K6_SCRIPT:/scripts/experiment.js:ro" \
    -e "AIOPS_DURATION=${TRAFFIC_SECONDS}s" \
    "$IMAGE" run --quiet /scripts/experiment.js

sleep 5

ensure_traffic_running() {
    [[ "$(docker inspect --format '{{.State.Running}}' "$TRAFFIC_CONTAINER")" == "true" ]]
}

ensure_traffic_running

# Phase 1: baseline.
record_event "baseline_started"
echo "Collecting baseline"
sleep "$BASELINE_SECONDS"

ensure_traffic_running
record_event "baseline_finished"

# Phase 2: CPU pressure.
FAULT_PENDING=1
record_event "fault_started"
echo "Injecting CPU pressure"

timeout --kill-after=5s 330s \
    docker exec -i "$APP" python - \
    --duration "$FAULT_SECONDS" \
    < "$STRESS_SCRIPT" \
    > "$RUN_DIR/cpu-pressure.log" 2>&1

FAULT_PENDING=0
record_event "fault_finished"

ensure_traffic_running

# Phase 3: recovery.
record_event "recovery_started"
echo "Observing recovery"
sleep "$RECOVERY_SECONDS"

ensure_traffic_running
record_event "recovery_finished"

# Wait for k6 to finish naturally.
TRAFFIC_RC=$(timeout 90s docker wait "$TRAFFIC_CONTAINER")
[[ "$TRAFFIC_RC" == "0" ]]

PHASES_COMPLETED=1

record_event "experiment_finished"
