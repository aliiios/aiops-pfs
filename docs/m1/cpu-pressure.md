# Controlled CPU Pressure Experiment

## Objective

Generate a controlled CPU anomaly on s3.lab-api for
ML evaluation and anomaly detection validation.

## Safety controls

- Execution restricted to node2.
- Exclusive lock preventing concurrent controlled scenarios.
- Application limited to 1 CPU and 256 MiB.
- Traffic generator limited to 0.5 CPU and 256 MiB.
- Persistent SSD storage required.
- Continuous healthy traffic paused during experimentation.
- Dedicated traffic generator using the private Docker network.
- Automatic cleanup and attempted healthy traffic restoration.

## Deployment

From the Ansible control machine:

```bash
ansible-playbook -i infra/ansible/inventory.ini \
    infra/ansible/deploy-scenarios.yml
```

## Execution

On node2:

```bash
sudo systemd-run \
    --unit="aiops-cpu-experiment-$(date +%s)" \
    --collect \
    /usr/bin/bash /srv/aiops/project/lab/scenarios/run-cpu.sh
```

## Experimental phases

| Phase | Duration | Purpose |
|---|---|---|
| Baseline | 300 s | Observe normal behaviour |
| CPU pressure | 300 s | Generate CPU saturation |
| Recovery | 300 s | Observe return to normal |

Dedicated k6 traffic runs at 2 requests per second
for 960 seconds.

Actual phase boundaries are recorded in timeline.ndjson.

## Evidence

Each experiment preserves:

- config.json
- run.started.ndjson
- run.finished.ndjson
- timeline.ndjson
- cpu_pressure.py
- experiment.js
- cpu-pressure.log
- k6-summary.log

The configuration hash and script fingerprints allow
independent integrity verification.

## Monitoring

```bash
sudo journalctl -u 'aiops-cpu-experiment-*' --utc --no-pager
sudo systemctl status aiops-traffic.service
```

## Dataset considerations

Only fault-phase windows fully contained within the
injection interval should be considered anomaly candidates.

Recovery and transition windows must remain distinguishable
from healthy observations.

Experimental timestamps use UTC.
