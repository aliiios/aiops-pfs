#!/usr/bin/env bash
set -euo pipefail

APP=aiops-s3-lab-api-1
IMAGE=grafana/k6:1.8.2
NETWORK=aiops-s3_default
HEALTH=http://10.10.1.3:8081/health
SERVICE=aiops-traffic.service
SCENARIO=ram_pressure
TARGET_ID=s3.lab-api

BASELINE_SECONDS=300
FAULT_SECONDS=300
RECOVERY_SECONDS=300
ALLOCATION_MIB=180
CUTOFF_MIB=230
# 45 chunks with 44 pauses of 200 ms. Leave room for scheduling and Docker.
RAMP_BUDGET=30
FAULT_TIMEOUT=$((FAULT_SECONDS + RAMP_BUDGET + 30))
TRAFFIC_SECONDS=$((BASELINE_SECONDS + FAULT_TIMEOUT + RECOVERY_SECONDS + 60))
WAIT_TIMEOUT=$((TRAFFIC_SECONDS - BASELINE_SECONDS - FAULT_SECONDS - RECOVERY_SECONDS + 30))

fail() { echo "ERROR: $*" >&2; exit 1; }
utc_now() { date -u +%Y-%m-%dT%H:%M:%SZ; }
fingerprint() { sha256sum "$1" | awk '{print $1}'; }
health() { curl -fsS --max-time 5 "$@" "$HEALTH" >/dev/null; }

[[ $(hostname -s) == node2 ]] || fail "Restricted to node2"
mountpoint -q /srv/aiops || fail "Persistent storage unavailable"
exec 9>/run/lock/aiops-lab-scenario.lock
flock -n 9 || fail "Another scenario is running"

STATE=$(docker inspect --format '{{.State.Running}} {{.HostConfig.NanoCpus}} {{.HostConfig.Memory}} {{.HostConfig.MemorySwap}}' "$APP")
[[ $STATE == "true 1000000000 268435456 536870912" ]] || fail "Unexpected lab-api state or limits"
APP_ID=$(docker inspect --format '{{.Id}}' "$APP")
APP_IMAGE_ID=$(docker inspect --format '{{.Image}}' "$APP_ID")
docker image inspect "$APP_IMAGE_ID" >/dev/null
IMAGE_ID=$(docker image inspect "$IMAGE" --format '{{.Id}}')
docker network inspect "$NETWORK" >/dev/null
systemctl is-active --quiet "$SERVICE"
health

RUN_ID=$(cat /proc/sys/kernel/random/uuid)
RUN_DIR="/srv/aiops/data/runs/$RUN_ID"
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
mkdir -p "$RUN_DIR"
STRESS_SCRIPT="$RUN_DIR/ram_pressure.py"
K6_SCRIPT="$RUN_DIR/experiment.js"
LOG="$RUN_DIR/ram-pressure.log"
cp "$SCRIPT_DIR/ram_pressure.py" "$STRESS_SCRIPT"
cp "$SCRIPT_DIR/../k6/experiment.js" "$K6_SCRIPT"
cp "${BASH_SOURCE[0]}" "$RUN_DIR/run-ram.sh"

record_event() {
    printf '{"run_id":"%s","event":"%s","timestamp_utc":"%s"}\n' \
        "$RUN_ID" "$1" "${2:-$(utc_now)}" >> "$RUN_DIR/timeline.ndjson"
}

# Read from the host to avoid charging a second Python interpreter to lab-api.
# Exit 3 distinguishes historical violations from an unsafe current state.
snapshot() {
    local state
    state=$(docker inspect --format '{{.Id}} {{.State.Pid}} {{.State.StartedAt}} {{.RestartCount}} {{.State.OOMKilled}}' "$APP") || return 1
    python3 -B - "$RUN_DIR" "$1" "$APP_ID" "$state" "$CUTOFF_MIB" "$ALLOCATION_MIB" <<'PY'
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

directory, phase, expected, state, cutoff, allocation = sys.argv[1:]
cid, pid, started, restarts, killed = state.split()
if cid != expected or int(pid) <= 0:
    sys.exit("Application container replaced or stopped")
entry = Path(f"/proc/{pid}/cgroup").read_text().strip()
if not entry.startswith("0::/") or entry == "0::/" or "\n" in entry:
    sys.exit("Cannot identify application cgroup v2")
root = Path("/sys/fs/cgroup") / entry[4:]
data = dict(timestamp_utc=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            container_id=cid, started_at=started, restart_count=int(restarts), oom_killed=killed)
for key in ("memory.current", "memory.max", "memory.peak", "memory.swap.current", "memory.swap.max"):
    data[key] = int((root / key).read_text())
for key in ("memory.events", "memory.swap.events"):
    data[key] = {k: int(v) for k, v in
                 (line.split() for line in (root / key).read_text().splitlines())}
path = Path(directory) / f"memory-{phase}.json"
path.write_text(json.dumps(data, indent=2) + "\n")
if (data["memory.max"] != 256 * 2**20 or data["memory.swap.max"] != 256 * 2**20
        or data["memory.swap.current"] or killed != "false"
        or not 0 < data["memory.current"] < (int(cutoff) - int(allocation)) * 2**20
        or not {"max", "oom", "oom_kill"} <= data["memory.events"].keys()
        or not {"high", "max", "fail"} <= data["memory.swap.events"].keys()):
    sys.exit(f"Unsafe memory state in {path}")
if phase != "before":
    before = json.loads((Path(directory) / "memory-before.json").read_text())
    if any(data[k] != before[k] for k in
           ("started_at", "restart_count", "memory.events", "memory.swap.events")):
        print(f"Restart or memory event detected in {path}", file=sys.stderr)
        sys.exit(3)
PY
}

snapshot before
STRESS_HASH=$(fingerprint "$STRESS_SCRIPT")
K6_HASH=$(fingerprint "$K6_SCRIPT")
RUNNER_HASH=$(fingerprint "$RUN_DIR/run-ram.sh")
cat > "$RUN_DIR/config.json" <<JSON
{
  "baseline_s": $BASELINE_SECONDS, "fault_s": $FAULT_SECONDS, "recovery_s": $RECOVERY_SECONDS,
  "allocation_mib": $ALLOCATION_MIB, "cutoff_mib": $CUTOFF_MIB,
  "ramp_budget_s": $RAMP_BUDGET, "fault_timeout_s": $FAULT_TIMEOUT,
  "cpu_limit": 1, "memory_limit": "256m", "memory_swap_limit": "512m",
  "rate": 2, "traffic_duration_s": $TRAFFIC_SECONDS, "k6_cpu_limit": 0.5, "k6_memory_limit": "256m",
  "network": "$NETWORK", "k6_image": "$IMAGE", "k6_image_id": "$IMAGE_ID",
  "app_image_id": "$APP_IMAGE_ID", "app_container_id": "$APP_ID",
  "stress_script_sha256": "$STRESS_HASH", "traffic_script_sha256": "$K6_HASH",
  "runner_script_sha256": "$RUNNER_HASH"
}
JSON
CONFIG_HASH=$(fingerprint "$RUN_DIR/config.json")
TRAFFIC_CONTAINER="aiops-k6-experiment-$RUN_ID"
GENERATOR_PAUSED=0
TRAFFIC_ATTEMPTED=0
FAULT_PENDING=0
PHASES_COMPLETED=0
CLIENT_PID=
START_EPOCH=$(date +%s)

# Use the workload's UTC timestamps, even when replaying a partial log on abort.
pressure_events() {
    local timestamp message
    local stage=0
    while read -r timestamp message; do
        case "$message" in
            "Holding allocation for $FAULT_SECONDS seconds")
                (( stage == 0 )) || return 1
                record_event ramp_finished "$timestamp" || return 1
                record_event fault_started "$timestamp" || return 1
                stage=1 ;;
            "RAM holding finished")
                (( stage == 1 )) || return 1
                record_event fault_finished "$timestamp" || return 1
                stage=2 ;;
            "RAM pressure cleanup complete")
                record_event pressure_cleanup_finished "$timestamp" || return 1
                if (( stage == 2 )); then stage=3; fi ;;
            "RAM pressure finished")
                (( stage == 3 )) || return 1
                stage=4 ;;
        esac
    done < "$LOG"
    (( stage == 4 ))
}

cleanup() {
    local rc=$? safe=1 status=failed_or_interrupted containers result
    trap - EXIT
    trap '' INT TERM HUP
    set +e
    [[ -f "$RUN_DIR/run.started.ndjson" ]] || exit "$rc"

    if [[ -n $CLIENT_PID ]]; then
        kill -TERM "$CLIENT_PID" 2>/dev/null
        wait "$CLIENT_PID"
    fi
    if (( FAULT_PENDING )); then
        if (( rc == 0 )); then rc=1; fi
        pressure_events
        record_event pressure_interrupted
        # A disconnected docker exec client does not prove the remote process exited.
        # A logged Python cleanup proves ExitStack already closed all mappings.
        if ! grep -q 'Z RAM pressure cleanup complete$' "$LOG"; then
            snapshot emergency
            record_event emergency_recovery_started
            if docker restart --timeout 10 "$APP_ID"; then
                record_event lab_container_restarted
            else
                record_event emergency_recovery_failed
                safe=0
            fi
        fi
    fi
    record_event cleanup_started || rc=1

    if (( TRAFFIC_ATTEMPTED )); then
        if containers=$(docker ps -a --format '{{.Names}}'); then
            if grep -Fxq "$TRAFFIC_CONTAINER" <<< "$containers"; then
                docker logs "$TRAFFIC_CONTAINER" > "$RUN_DIR/k6-summary.log" 2>&1 || rc=1
                docker rm -f "$TRAFFIC_CONTAINER" || { safe=0; rc=1; }
            else
                rc=1
            fi
        else
            safe=0
            rc=1
        fi
    fi

    health --retry 12 --retry-connrefused --retry-delay 5 || { safe=0; rc=1; }
    snapshot after
    result=$?
    if (( result != 0 )); then
        rc=1
        record_event memory_check_failed
        # A changed event history invalidates the run, even after safe recovery.
        if (( result != 3 )); then safe=0; fi
    fi
    if (( GENERATOR_PAUSED )); then
        if (( safe )) && systemctl start "$SERVICE" && systemctl is-active --quiet "$SERVICE"; then
            record_event healthy_generator_resumed || rc=1
        else
            record_event healthy_generator_resume_failed
            echo "ERROR: Verify lab-api and continuous traffic manually" >&2
            rc=1
        fi
    fi
    record_event cleanup_finished || rc=1
    if (( PHASES_COMPLETED && rc == 0 )); then
        status=completed
    elif (( rc == 0 )); then
        rc=1
    fi
    printf '{"run_id":"%s","end_utc":"%s","duration_s":%s,"status":"%s","exit_code":%s}\n' \
        "$RUN_ID" "$(utc_now)" "$(( $(date +%s) - START_EPOCH ))" "$status" "$rc" \
        > "$RUN_DIR/run.finished.ndjson.tmp" &&
        mv "$RUN_DIR/run.finished.ndjson.tmp" "$RUN_DIR/run.finished.ndjson" ||
        { echo "ERROR: Cannot publish finishing metadata" >&2; exit 1; }
    echo "Experiment $RUN_ID finished: $status"
    exit "$rc"
}

trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

printf '{"run_id":"%s","target_id":"%s","scenario":"%s","start_utc":"%s","status":"running","config_hash":"%s"}\n' \
    "$RUN_ID" "$TARGET_ID" "$SCENARIO" "$(utc_now)" "$CONFIG_HASH" > "$RUN_DIR/run.started.ndjson.tmp"
mv "$RUN_DIR/run.started.ndjson.tmp" "$RUN_DIR/run.started.ndjson"
record_event preflight_passed
echo "Experiment ID: $RUN_ID"

GENERATOR_PAUSED=1
systemctl stop "$SERVICE"
RUNNING=$(docker ps --format '{{.Names}}')
if grep -Fxq aiops-k6-continuous <<< "$RUNNING"; then fail "Continuous traffic still running"; fi
record_event healthy_generator_paused

TRAFFIC_ATTEMPTED=1
docker run -d --pull=never --name "$TRAFFIC_CONTAINER" --network "$NETWORK" \
    --cpus 0.5 --memory 256m --cap-drop ALL --security-opt no-new-privileges:true \
    -v "$K6_SCRIPT:/scripts/experiment.js:ro" -e "AIOPS_DURATION=${TRAFFIC_SECONDS}s" \
    "$IMAGE_ID" run --quiet /scripts/experiment.js

ensure_traffic_running() {
    [[ $(docker inspect --format '{{.State.Running}}' "$TRAFFIC_CONTAINER") == true ]] ||
        fail "Dedicated k6 traffic stopped"
}

sleep 5
ensure_traffic_running
record_event baseline_started
sleep "$BASELINE_SECONDS"
ensure_traffic_running
health
snapshot pre-fault
record_event baseline_finished

record_event ramp_started
FAULT_PENDING=1
timeout --kill-after=5s "${FAULT_TIMEOUT}s" docker exec -i "$APP_ID" python -B - \
    --duration "$FAULT_SECONDS" --allocation-mib "$ALLOCATION_MIB" --cutoff-mib "$CUTOFF_MIB" \
    < "$STRESS_SCRIPT" > "$LOG" 2>&1 &
CLIENT_PID=$!
PRESSURE_RC=0
wait "$CLIENT_PID" || PRESSURE_RC=$?
CLIENT_PID=
if (( PRESSURE_RC != 0 )); then exit "$PRESSURE_RC"; fi
grep -q 'Z RAM pressure cleanup complete$' "$LOG" || fail "Missing cleanup confirmation"
FAULT_PENDING=0
pressure_events || fail "Incomplete pressure markers"
snapshot post-fault
ensure_traffic_running
health

record_event recovery_started
sleep "$RECOVERY_SECONDS"
ensure_traffic_running
record_event recovery_finished
TRAFFIC_RC=$(timeout --kill-after=5s "${WAIT_TIMEOUT}s" docker wait "$TRAFFIC_CONTAINER")
[[ $TRAFFIC_RC == 0 ]] || fail "k6 exited with $TRAFFIC_RC"
PHASES_COMPLETED=1
record_event experiment_finished
