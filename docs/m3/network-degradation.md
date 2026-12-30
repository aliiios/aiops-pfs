# M3 Controlled Network Degradation Scenario

## Objective

Evaluate anomaly detection using a controlled increase in
application health-probe latency.

The scenario affects only the isolated Blackbox probe path.
It does not modify SSH, host networking, database connectivity
or application resource limits.

## Integration contract

- Target: s3.lab-api
- Profile: lab_api
- Proxy: 10.10.1.3:18081/health
- Upstream: 10.10.1.3:8081/health
- Proposed authorized source: 10.10.1.1
- Default delay: 250 ms
- Maximum delay: 500 ms
- Maximum fault duration: 600 seconds
- Maximum session duration: 2400 seconds
- Canonical metric: aiops:latency_ms

M1 must confirm the actual Blackbox source address.
Wildcard network binding is prohibited.

## Proposed scientific experiment

| Phase | Duration | Injected latency |
|---|---:|---:|
| Baseline | 600 s | 0 ms |
| Fault | 600 s | 250 ms |
| Recovery | 600 s | 0 ms |

Three independent repetitions per evaluation partition
are proposed, subject to M1 and M2 qualification.

A shorter initial pilot is recommended.

## Controller interface

Run the controller as a dedicated unprivileged service.

Private directories must have mode 0700.
The Unix socket and journal use mode 0600.

Commands must execute as the same service user.

### Start

    python3 -m lab.scenarios.network.control \
        --socket "$SOCKET" \
        --run-id "$RUN_ID" \
        start --journal "$JOURNAL" --session-s 2400

### Arm

    python3 -m lab.scenarios.network.control \
        --socket "$SOCKET" \
        --run-id "$RUN_ID" \
        arm --delay-ms 250 --duration-s 600

### Status

    python3 -m lab.scenarios.network.control \
        --socket "$SOCKET" \
        --run-id "$RUN_ID" status

### Cancel

    python3 -m lab.scenarios.network.control \
        --socket "$SOCKET" \
        --run-id "$RUN_ID" cancel

### Stop

    python3 -m lab.scenarios.network.control \
        --socket "$SOCKET" \
        --run-id "$RUN_ID" stop

## M1 responsibilities

- Validate the actual Blackbox source address.
- Integrate the controller with Ansible and systemd.
- Preserve the canonical target identity.
- Provide temporary probe routing and automatic rollback.
- Verify the original probe after restoration.
- Prevent overlapping experiments.

## M2 responsibilities

- Verify UTC phase boundaries and evidence hashes.
- Exclude transition and recovery windows.
- Verify canonical feature coverage.
- Approve eligible experiment runs.
- Assign chronological run-disjoint partitions.

## Validation status

Local proxy and controller tests passed.
CloudLab deployment and live qualification remain pending.
Local-only evidence must not enter the scientific dataset.
