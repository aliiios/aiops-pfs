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

## Operations
- Start: sudo systemctl start aiops-traffic
- Stop: sudo systemctl stop aiops-traffic
- Status: sudo systemctl status aiops-traffic
- Logs: sudo journalctl -u aiops-traffic

Run metadata and k6 logs are stored in:
 /srv/aiops/data/runs/<run_id>/

## Validation
- Calibration: 2219 requests, no errors or dropped iterations.
- Ansible deployment: successful.
- systemd activation: successful.
- Initial traffic: 2 requests/second confirmed.
- Automatic cycle renewal: validation pending.
