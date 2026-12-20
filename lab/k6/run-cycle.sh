#!/usr/bin/env bash
set -euo pipefail

PROJECT=/srv/aiops/project
COMPOSE="$PROJECT/infra/compose.traffic.yml"

RUN_ID=$(cat /proc/sys/kernel/random/uuid)
RUN_DIR="/srv/aiops/data/runs/$RUN_ID"
START=$(date -u +%Y-%m-%dT%H:%M:%SZ)
START_EPOCH=$(date +%s)

mkdir -p "$RUN_DIR"

printf '{"run_id":"%s","target_id":"s3.lab-api","scenario":"healthy_variable","start_utc":"%s","status":"running"}\n' \
    "$RUN_ID" "$START" > "$RUN_DIR/run.started.ndjson"

echo "Starting traffic cycle: $RUN_ID"

RC=0

docker compose -f "$COMPOSE" run \
    --rm --no-deps -T \
    --name aiops-k6-continuous generator \
    > "$RUN_DIR/k6-summary.log" 2>&1 || RC=$?

END=$(date -u +%Y-%m-%dT%H:%M:%SZ)
ELAPSED=$(( $(date +%s) - START_EPOCH ))

if [ "$RC" -eq 0 ] && [ "$ELAPSED" -ge 3600 ]; then
    STATUS=completed
else
    STATUS=failed_or_interrupted
    RC=1
fi

printf '{"run_id":"%s","end_utc":"%s","duration_s":%s,"status":"%s","exit_code":%s}\n' \
    "$RUN_ID" "$END" "$ELAPSED" "$STATUS" "$RC" \
    > "$RUN_DIR/run.finished.ndjson"

echo "Cycle $RUN_ID finished: $STATUS"

exit "$RC"
