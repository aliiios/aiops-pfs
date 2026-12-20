# Continuous Traffic Generator

## Architecture

Ansible deploys the k6 script, Docker Compose configuration
and systemd service on node2.

## Workload

Automated one-hour cycles with variable traffic between
2 and 20 requests per second.

## Safety

- CPU limit: 0.5 CPU
- Memory limit: 256 MiB
- Runtime limit: 65 minutes
- Automatic renewal only after successful completion
- Private Docker network
- Persistent storage on /srv/aiops

## Operations

- Start: sudo systemctl start aiops-traffic
- Stop: sudo systemctl stop aiops-traffic
- Status: sudo systemctl status aiops-traffic
- Logs: sudo journalctl -u aiops-traffic

## Run Metadata and Configuration Provenance

Each run has a unique UUID and stores its metadata,
configuration snapshots and logs in:

    /srv/aiops/data/runs/<run_id>/

### Continuous traffic runs

- continuous.js: saved k6 script
- compose.resolved.yml: resolved Docker Compose configuration
- config.json: experiment configuration manifest
- run.started.ndjson: startup metadata and config_hash
- run.finished.ndjson: final status, duration and exit code
- k6-summary.log: traffic execution results

### CPU pressure experiments

CPU experiments additionally preserve the workload script,
traffic script, phase timeline and CPU pressure logs.

The runner executes the saved script snapshots instead
of the shared deployment files.

### Configuration hash

config_hash is the SHA-256 digest of config.json,
calculated before starting the workload.

The manifest contains script fingerprints and the observed
container image identity at startup.

The resolved Compose snapshot contains run-specific mount
paths, so identical workload parameters do not necessarily
produce identical configuration hashes across different runs.

### Run lifecycle

- running: startup metadata has been published
- completed: the runner completed successfully
- failed_or_interrupted: unsuccessful or interrupted run

Starting and finishing metadata are published atomically
using temporary files followed by a rename.

Bash EXIT, TERM and INT traps handle graceful termination.
An abrupt power failure, SIGKILL or storage failure may
still leave incomplete metadata requiring reconciliation.

All metadata timestamps use UTC.

## Validation

- Calibration: 2219 requests, no errors or dropped iterations.
- Ansible deployment: successful.
- systemd activation: successful.
- Initial traffic: 2 requests/second confirmed.
- Automatic cycle renewal: verified.
- Configuration snapshot validation: passed.
- Bash syntax validation: passed.
- Improved runners deployed on node2.
- Runtime validation of configuration hashes and
  graceful interruption metadata: pending.
