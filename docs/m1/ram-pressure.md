# Controlled RAM pressure on node2

**CloudLab validation passed on 2026-12-24.** The 300-second hold raised
mean RAM utilization from 5.59% during baseline to 80.16% across four
complete hold windows. Mean utilization returned to 5.62% across four
complete recovery windows. Additional independent experiments are required
to establish repeatability under different workload conditions.

## Verified run on node2

| Field | Recorded value |
|---|---|
| Target and scenario | `s3.lab-api`, `ram_pressure` |
| Run ID | `3a2a3548-7ea8-4631-b570-85550527aa4b` |
| Transient unit | `aiops-ram-experiment-20261224T193209Z-d29eb54b.service` |
| Configuration SHA-256 | `104f071caa63e70220b972d5b23dfc6cc99f9f8cc9831d583dd988c781417af4` |
| Final metadata | `completed`, exit code 0, duration 1,022 s |

The archived configuration matched the startup hash. The saved workload,
runner and k6 script matched their recorded SHA-256 fingerprints and local
files. Docker confirmed both image IDs.

| UTC on 2026-12-24 | Event |
|---|---|
| 19:32:09 | Run started and preflight passed |
| 19:32:10 | Continuous traffic paused |
| 19:32:15–19:37:15 | Baseline, 300 s |
| 19:37:15–19:37:25 | Ramp to 180 MiB, 10 s |
| 19:37:25–19:42:25 | Full allocation held, 300 s |
| 19:42:25 | Python closed the mappings and completed cleanup |
| 19:42:25–19:47:25 | Recovery, 300 s |
| 19:49:10 | Dedicated k6 traffic finished and runner cleanup began |
| 19:49:11 | Continuous traffic resumed and the run completed |

Cgroup memory measured 13.74 MiB immediately before injection, peaked at
206.34 MiB, fell to 13.76 MiB on release and measured 13.95 MiB at final
cleanup. The peak stayed 23.66 MiB below the safety cutoff. Observed swap
usage and all memory and swap event counters remained zero. The application
kept its container ID and start time with zero restarts and no OOM kill.

All 2,041 k6 requests returned HTTP 200 at 2.001 requests/s, with zero
failed checks, 0.988 ms mean latency and 1.13 ms p95 latency. Prometheus
returned 68 samples per metric at 15-second intervals, with no gaps across
the five series. Peak RAM was 80.32%, peak CPU was 1.64%, availability
remained 100%, errors stayed at 0% and mean probe latency was 2.156 ms.

The intentional pause produced exit code 143 for the previous healthy
cycle. The runner removed dedicated k6 traffic and automatically restored
`aiops-traffic.service` at 19:49:11 UTC. The journal confirmed a new cycle
`5306c61d-d6cf-45e7-b538-ba55fc54c289`. The continuous container was running,
the health endpoint returned HTTP 200 and the scenario lock was available.

## Architecture and safety

[run-ram.sh](../../lab/scenarios/run-ram.sh) runs as a transient systemd service on
node2. It requires the persistent mount at `/srv/aiops`, local application and k6
images, a healthy lab-api, active continuous traffic and the Docker network
`aiops-s3_default`. It shares the exclusive lock
`/run/lock/aiops-lab-scenario.lock` with the CPU scenario.

The runner stops [continuous traffic](traffic-generator.md), verifies that
`aiops-k6-continuous` is absent, then starts one dedicated k6 container using
[experiment.js](../../lab/k6/experiment.js). It streams the saved
[Python workload](../../lab/scenarios/ram_pressure.py) through Docker exec into
`aiops-s3-lab-api-1`. The application and workload share the same cgroup v2
limits and appear together in the metrics for `s3.lab-api`.

| Resource | Setting |
|---|---|
| lab-api | 1 CPU, 256 MiB RAM, 512 MiB combined RAM and swap |
| Dedicated k6 | 0.5 CPU, 256 MiB RAM, 2 requests/s for 1,020 s |
| Additional RAM | 180 MiB in 4 MiB anonymous mappings |
| Total cgroup safety cutoff | 230 MiB |
| Preflight and recovery checks | Below 50 MiB current usage and zero swap |
| Workload timeout | 360 s including ramp and execution margin |
| Service runtime and stop allowance | 25 min runtime, 5 min for graceful shutdown |

The workload writes to every page, checks projected usage before allocation,
checks again after each chunk and polls about every 200 ms during the hold.
Reaching or projecting the cutoff, active swap, changes to monitored memory
or swap event counters, or missing required readings abort the workload.
The cutoff is a userspace check. Concurrent allocations can occur between samples.
The kernel limit remains 256 MiB.

## Phases and M2 labeling

| Phase | Planned duration | Timeline boundaries |
|---|---|---|
| Baseline | 300 s | `baseline_started` to `baseline_finished` |
| Gradual allocation | About 8.8 s of pauses plus overhead | `ramp_started` to `ramp_finished` |
| RAM hold | 300 s | `fault_started` to `fault_finished` |
| Release and checks | Variable | `fault_finished` through `pressure_cleanup_finished` to `recovery_started` |
| Recovery | 300 s | `recovery_started` to `recovery_finished` |

The runner waits for k6 to finish naturally after recovery. It copies UTC hold
boundaries from `ram-pressure.log` into `timeline.ndjson` after the workload exits.
During injection, follow the Python log for current progress. Timestamps have
one-second resolution. For a validated run, select only windows fully contained
within the actual hold. Keep ramp, release and recovery separate. Exclude
interrupted runs and runs with missing markers from successful fault labels.

The [Prometheus rule](../../monitoring/prometheus/rules/lab.yml) records
`aiops:ram_pct{target_id="s3.lab-api"}` every 15 seconds using cAdvisor working
set divided by the memory limit. The safety check uses total `memory.current`,
which can include additional cache. Compare the time series with the log and
snapshots. A cgroup peak can predate the experiment.

### M2 window selection for the verified run

Use the [feature contract](../../contracts/sql/features.md) and UTC
`window_end` values on 2026-12-24. Each window covers `(end - 60 s, end]`.
The first elevated RAM sample was at 19:37:52 and the first recovered
sample at 19:42:52. Both lagged their respective workload boundaries by
about 27 seconds. Keep the logged boundaries as ground truth and measure
lag independently for each run. The 15-second ETL grace period does not
correct this delay.

| UTC window end | Mean RAM | RAM anomaly candidate | Conservative multivariate candidate |
|---|---:|---|---|
| 19:39:00 | 80.18% | Yes | No |
| 19:40:00 | 80.17% | Yes | Yes |
| 19:41:00 | 80.08% | Yes | Yes |
| 19:42:00 | 80.21% | Yes | Yes |

All four windows contain four elevated RAM samples. CPU and error rate
use a one-minute rate calculation before M2 aggregation. The first window
can therefore include pre-hold activity. Use the last three for strict
multivariate evaluation, subject to M2 quality checks.

| Other UTC window ends | Treatment |
|---|---|
| 19:33 | Exclude startup and traffic handoff. |
| 19:34–19:37 | Experimental baseline controls. Omit 19:34 for strict rate comparisons. |
| 19:38 | Exclude mixed injection, three low samples and one high (24.15% mean). |
| 19:43 | Exclude mixed release, three high samples and one low (61.53% mean). |
| 19:44–19:47 | Keep recovery separate. Omit 19:44 for strict rate comparisons. |
| 19:48–19:49 | Exclude the recovery boundary and dedicated traffic tail. |
| 19:50 | Exclude the handoff back to continuous traffic based on the timeline. This window extends beyond the query interval. |

Keep experimental controls and recovery out of automatic healthy training
selection. Store phase labels separately from model inputs.

## Local validation and deployment

Run from the repository root. The infrastructure CI job uses the same unittest
command. Python tests simulate page writes, time and cgroup readings. Runner
tests use a temporary script copy, inert workload files, synthetic accounting
and an isolated command path with fake Docker, systemctl and curl commands.

```bash
python3 -B -m unittest discover -s tests/lab -v
bash -n lab/scenarios/run-ram.sh
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/deploy-scenarios.yml --syntax-check
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/deploy-scenarios.yml --list-hosts
```

For an approved deployment, confirm node2 is the only target and no experiment
is active. Run check mode first. Stop for unexpected CPU or shared k6 changes.

```bash
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/deploy-scenarios.yml --limit node2 --check
```

After reviewing the changes, deploy through Ansible from the control machine.

```bash
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/deploy-scenarios.yml --limit node2
sha256sum lab/scenarios/ram_pressure.py lab/scenarios/run-ram.sh
```

Compare the hashes with the deployed files on node2. Expect root ownership,
mode 0644 for Python and 0755 for Bash. Deployment does not start the scenario.

## Operating an approved run

For a new, separately authorized experiment, check Prometheus readiness on
node0 with `curl -fsS http://127.0.0.1:9090/-/ready` and verify fresh RAM and
availability samples. On node2, confirm the application is healthy, continuous
traffic is active, swap is unused and no experiment owns the scenario lock.

```bash
cd /srv/aiops/project/lab/scenarios
stat -c '%U:%G %a %n' ram_pressure.py run-ram.sh
sha256sum ram_pressure.py run-ram.sh
curl -fsS http://10.10.1.3:8081/health
systemctl is-active aiops-traffic.service
sudo docker ps --format '{{.Names}} {{.Status}}'
sudo flock -n /run/lock/aiops-lab-scenario.lock true
```

Launch once on node2 only after the checks pass. Skip this step for an
existing run. If the SSH session disconnects, inspect the unit and journal
before taking further action.

```bash
unit="aiops-ram-experiment-$(date -u +%Y%m%dT%H%M%SZ)-$(cut -c1-8 /proc/sys/kernel/random/uuid).service"
echo "$unit"
sudo systemd-run --unit="$unit" --collect --property=Type=exec \
    --property=RuntimeMaxSec=25min --property=TimeoutStopSec=5min \
    --property=Restart=no /usr/bin/bash /srv/aiops/project/lab/scenarios/run-ram.sh
```

Use the recorded unit name for an existing run. Read the experiment ID from
the journal and set `run_id` to that UUID.

```bash
sudo journalctl -u "$unit" --utc --no-pager
run_dir="/srv/aiops/data/runs/$run_id"
sudo cat "$run_dir/run.started.ndjson" "$run_dir/timeline.ndjson"
sudo docker ps --format '{{.Names}} {{.Status}}'
```

During baseline, expect only `aiops-k6-experiment-<run_id>` among k6 containers.
An intentional interruption can produce **systemd exit code 143** (SIGTERM)
for `aiops-traffic.service`. The unit can show `failed` and the interrupted
healthy cycle can record `failed_or_interrupted`. Confirm the stop in the
journal and the `healthy_generator_paused` event. Do not start continuous
traffic during the experiment. An unexplained exit or a failed restoration
requires investigation.

## Recovery and evidence

For an authorized early stop, use `sudo systemctl stop "$unit"` on node2
and allow cleanup to finish. Python closes its mappings on completion,
exceptions and graceful interruption. If an interrupted workload lacks a
cleanup confirmation, the runner attempts an emergency application restart.
That run is unsuccessful even if the application recovers.

The runner removes dedicated traffic and checks health and memory before
resuming continuous traffic. Changed memory events or a restart invalidate
the run even when current conditions allow restoration. If cleanup cannot
establish safety, investigate the journal, application and remaining containers
before restoring traffic. Confirm `healthy_generator_resumed`, active
`aiops-traffic.service`, running `aiops-k6-continuous` and HTTP 200 after cleanup.

Preserve the run directory under `/srv/aiops/data/runs/<run_id>/`.

| Artifact | Review |
|---|---|
| `run.started.ndjson`, `run.finished.ndjson` | Atomically published start and finish records. Check run ID, UTC timestamps, final status, duration and exit code. |
| `config.json` | Parameters, resource limits, network, image IDs, container ID and script fingerprints. Compare its SHA-256 with the startup `config_hash`. |
| `run-ram.sh`, `ram_pressure.py`, `experiment.js` | Compare SHA-256 of each saved script with the corresponding config field. |
| `timeline.ndjson`, `ram-pressure.log`, `k6-summary.log` | Reconcile phase boundaries, pressure release, HTTP checks and request counts. |
| `memory-{before,pre-fault,post-fault,after}.json` | Compare memory, swap, events, container identity, start time and restart count. Check `memory-emergency.json` if recovery was attempted. |

Retain a UTC dashboard capture spanning baseline through recovery with RAM,
availability, latency and request rate. Record the actual hold duration, peak
observed working set, event deltas, k6 results and restored traffic before
marking live validation complete.
