# Progressive disk experiment for s3.host

Implements the design in [merged PR #83](../m1-disk-scenario-proposal.md)
and M3's approved review: canonical `aiops:disk_pct{target_id="s3.host"}`,
15-minute baseline, 15–30-minute progressive growth, at least 10-minute
recovery; six consecutive historical minute windows and 300-second forecast
horizon. No deployment, experiment, mount modification or metric-contract
change was performed for this implementation.

## Read-only capacity decision

[Retained snapshot](evidence/disk-capacity-20261228/read-only.json),
2026-12-28 16:01:35–16:01:38 UTC: `/dev/sdc1`, ext4, `/srv/aiops`,
471,415,693,312 bytes total and 445,587,951,616 available. statvfs and
node-exporter both report approximately **5.47876%** used; the canonical
Prometheus recording for `s3.host` reports **5.478758%**. Exporter readonly=0.
The rule in [host.yml](../../monitoring/prometheus/rules/host.yml) selects
exactly that mount. The snapshot is a point-in-time check, not execution approval.

Reaching 80% would require approximately **351.3 GB (327.2 GiB)** of writes
on shared service storage. That is refused. Default 6 GiB produces a projected
**1.37 percentage-point** increase, around 6.85% final usage: a non-crossing
slope, not an approach-to-80 or threshold-crossing qualification. The old local
256 MiB draft would produce only ~0.057 percentage points. Its useful run-owned
payload, hash, lock, capacity and cleanup concepts are retained; the worker now
runs on the host rather than trying to execute a host file inside lab-api.
The original local draft is left unchanged outside this PR worktree.

An isolated filesystem cannot silently substitute for `/srv/aiops`: the existing
recording would not measure it. Provisioning/remapping an isolated filesystem
requires a separately reviewed metric-contract/deployment change with M2/M3.
This PR creates or changes no mounts and claims no isolated threshold experiment.

## Bounds, phases and cleanup

`disk_saturation.py` uses a canonical UUID directory, a shared nonblocking
`/run/lock/aiops-lab-scenario.lock`, and persistent pending-cleanup state under
`/var/lib/aiops-disk-scenario`. It refuses unfinished disk recovery or leftover
experiment traffic, requires healthy bounded lab-api and a cached k6 image,
and never pulls images or recreates the application.

The budget is the minimum of the requested cap (default 6144 MiB; hard maximum
8192 MiB), 2% of the filesystem and headroom beyond the reserve. Reserve is
at least 16 GiB **and** 15% of filesystem capacity. Requests too small for an
operational 1 percentage-point signal are refused; that engineering guard is
not an M3-approved minimum effect-size or model acceptance criterion. Average
rate cannot exceed 8 MiB/s, chunks are at most 4 MiB, writes are real bytes
with fsync and a pacing floor, and usage must stay at or below 82%. Capacity,
mount identity, application health and exporter filesystem identity are checked
repeatedly; failures abort and trigger cleanup. Baseline is 900 seconds; growth
900–1800 seconds; recovery 600–900 seconds. Growth has at most 60 seconds of
execution margin and is not an abrupt preallocation followed by a hold.

A requested `disk_target_pct` (for example 79.5 or 80.5) is accepted only when
all budgets permit it from the observed baseline. The shared node2 snapshot
does not permit either. Services concurrently consuming storage can shorten a
run; the reserve is a sampled userspace guard, not a filesystem quota or proof
that arbitrary concurrent writes cannot exhaust disk. Coordinate a staffed lab
window; never bypass admission guards to obtain a threshold crossing.

Recurring traffic is stopped only after recording run state; a dedicated
2-request/s k6 container uses 0.5 CPU/256 MiB. Normal traffic is restored only
after payload removal and health checks. The supervised worker has CPUQuota=20%,
MemoryMax=128M and IOWeight=10. The transient unit kills the entire cgroup at
3900 seconds; ExecStopPost runs cleanup independently after abnormal main-process
termination. Cleanup unlinks only the exact regular, single-linked run payload,
removes only its named k6 container, retains evidence and marks an interrupted
run. Failure leaves pending state and blocks the next run. Cold host/daemon loss
cannot run ExecStopPost: an operator must inspect and invoke cleanup under the
shared lock before another experiment. No SIGKILL/power-loss automatic-cleanup
guarantee is claimed beyond a functioning systemd manager.

Completion has one publisher under the existing scenario lock: cleanup first
removes the payload/load and verifies service health and traffic restoration,
then publishes the verified outcome. The pending-state journal can retain a
verified outcome across interruption before publication; it is never an
importable finish record. The final file is written and fsynced privately,
atomically renamed, and its directory fsynced. A published terminal record is
never replaced, including repeated ExecStopPost cleanup. Failed cleanup leaves
no new terminal record and retains pending recovery state. Final metadata
includes M2-compatible positive duration, UTC interval, status/exit code and
configuration hash. Once the terminal file is visible, a cleanup retry only
removes the external pending-state pointer and returns: it never appends to
`timeline.ndjson`, rewrites k6/phase logs or changes any transferable evidence.
This also covers interruption after the final rename but before pending-state
removal, so M2's immutable/ignore-existing transfer generations remain consistent. Normal success never emits a provisional failed record.

Success requires at least ten recovery minutes and available-space recovery
within max(256 MiB, 10% of the payload) of baseline, plus a zero k6 exit and
normal traffic resumed. Background writes can invalidate this check; do not
relabel a failed recovery as healthy. Independent repetitions and M2/M3 dataset
qualification remain necessary; aim for M3's three independent repetitions per
partition where feasible, without executing them in this PR.

## Evidence and proposed launch after separate approval

The run preserves `config.json` and SHA-256 in both lifecycle records, worker
and traffic script hashes/copies, images, mount device, baseline capacity,
canonical preflight sample, UTC phase records (including partial phases),
`disk-utilization.ndjson` (statvfs and raw exporter values), `writes.ndjson`,
k6 summary and cleanup events. `timeline.ndjson` carries phase boundaries for
M1→M2's allowlisted transport. Do not confuse exporter/stat observations with
retained canonical Prometheus samples or a completed forecast evaluation.

Staging syntax validation covers the CPU, RAM and disk wrappers with `bash -n`
and a boolean `changed_when: false`. Parsed-task regressions protect against a
misplaced list item becoming a runtime condition that syntax checking accepts.

Static deployment and asynchronous launch are separate procedures. Neither
command was run against node2:

```sh
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/deploy-scenarios.yml --limit node2
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/launch-disk-saturation.yml \
  --limit node2 -e disk_launch=true -e disk_max_mib=6144 -e disk_growth_s=1800
```

Launch queries node0's canonical series and requires a fresh single sample;
capacity preflight runs before starting a systemd unit. The controller returns
immediately after unit submission with UUID, path and expected phase seconds
(default 3300 seconds, plus cleanup/load margin; hard runtime 3900 seconds).
It does not wait/poll for completion. Admission can still reject asynchronously
if conditions change; submission is not evidence that the fault started.

Later, inspect these read-only results using the returned UUID:

```sh
ssh node2 'sudo journalctl -u aiops-disk-UUID --utc --no-pager'
ssh node2 'sudo cat /srv/aiops/data/runs/UUID/run.finished.ndjson'
```

Use exact saved run UTC start/end on node0 to retain canonical samples before
TSDB retention expires (existing 15-second interval; use a 60-second step for
M3 minute observations only when explicitly aggregating):

```sh
sudo docker exec aiops-s1-prometheus-1 /bin/promtool query range \
  --start=RUN_START_UTC --end=RUN_END_UTC --step=15s \
  http://127.0.0.1:9090 'aiops:disk_pct{target_id="s3.host"}'
```

Save that output with checksums in the evidence bundle. Compare canonical/raw
measurements, peak, slope, phase containment and recovery before M2/M3 review;
raw local observations alone do not prove canonical sample coverage. The
scenario never approves runs or changes feature names/labels.

## Offline validation and remaining limits

```sh
python3 -B -m unittest discover -s tests/lab -v
bash -n lab/scenarios/run-disk-saturation.sh
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/deploy-scenarios.yml --syntax-check
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/launch-disk-saturation.yml --syntax-check
(cd docs/m1/evidence/disk-capacity-20261228 && sha256sum -c SHA256SUMS)
```

Tests exercise measured capacity/non-crossing admission, feasible near-threshold
budgets, hard/rate/reserve bounds, real tiny progressive writes, low-space abort,
partial UTC phases, unrelated-file preservation, interrupted-run recovery,
failed cleanup state and wrong-run rejection. Live growth signal, service impact,
SIGKILL supervisor recovery, full duration, canonical coverage and forecast
accuracy remain unmeasured until an independently approved run. Current capacity
rules out a safe shared-filesystem 80% crossing; no deployment approval is implied.
