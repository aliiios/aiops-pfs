# Host CPU and RAM pressure on node2

Implementation and offline validation only. **No deployment, payload, experiment
or live recovery test was executed.** Existing CPU/RAM Python workers and shell
wrappers target the application container `s3.lab-api`; they are preserved.
No native host CPU/RAM implementation was found in mapped scenario paths,
linked drafts or the existing host-related branches/PRs before this work.

The new `lab/scenarios/host_pressure.py` records `target_id=s3.host`, profile
`host`, scenario `cpu_pressure` or `ram_pressure`, and canonical
`aiops:cpu_pct` / `aiops:ram_pct`. Target identity distinguishes these runs
from application-container experiments; no metric names, recording rules,
labels, catalogue approvals or feature schemas are changed.

## Proposed parameters for M3 review

| Parameter | Initial proposal | Enforced envelope |
|---|---|---|
| Baseline / fault / recovery | 600 / 600 / 600 seconds | Each 300–1,800 seconds |
| Ramp | Measured separately | At most 120 seconds; never a healthy/fault label |
| CPU | 50% of online host CPUs, rounded down to whole workers | 10–75%; at most 64 workers; reserve at least two CPUs and 25% of CPUs |
| RAM | Additional 8,192 MiB of page-touched anonymous memory | 256–32,768 MiB; 1–40% of total RAM; no silent clamping |
| Memory reserve | At least 4 GiB or 25% of total, whichever is larger | Must remain available after payload limit and supervisor allowance |
| Repetitions | Three independent runs per scenario in each evaluation partition | Proposal from the existing M3 protocol, not a scientific sufficiency guarantee |

CPU load is confined to the selected logical CPU set and a matching hard CPU quota.
This reserves logical CPUs; it does not change normal-service affinity or claim
exclusive physical-core isolation.
Its cgroup memory ceiling is 512 MiB. RAM load has a 25%-of-one-core quota,
an allocation-plus-128-MiB memory ceiling and zero permitted swap. The root
supervisor has its own 10%-of-one-core/256-MiB limits. The defaults are subject
to live hardware/headroom checks; the plan fails rather than increasing a cap.
These are additional allocations/utilization budgets, not closed-loop promises
of a particular canonical utilization or of crossing an anomaly threshold.

On a 32-CPU, 64-GiB example, the CPU plan selects 16 CPUs; RAM adds 12.5
percentage points of total memory. This is a numerical example, **not a new
node2 capacity measurement**. Canonical response, service latency and recovery
must be measured before M3 accepts any experimental signal.

Default duration is about **30 minutes plus ramp/release overhead**. Review
an initial >=10-minute clean cooldown between independent UUIDs, including
no active load/recovery unit, recovered reserves/PSI, healthy monitoring and
unchanged normal services. A proposed 12-run validation/test campaign would
need roughly six hours of measured phases plus ramps/cooldowns. Do not schedule
it automatically or infer approval from this estimate.

M2/M3 must agree future chronological collection boundaries before execution.
Preserve the existing train/validation ends, 660-second embargo, four reserved
held-out UUIDs and CF6C exclusion. New runs cannot backfill past partitions.
Training remains separately confirmed healthy runs; phased fault baselines
are not automatically added to training.

## Admission and safety

### Isolated payload correction after 1 January 2027

Run `8616daa7-7b9a-4da0-a08c-633c5e69a8f8` remains failed, not qualified:
14:28:20.615812–14:38:58.178749 UTC, config SHA-256
`630fc2f37ea77aff056275b5435520be100533906d2c5b428e839c62ac4cf930`.
Its baseline finished; ramp failed before a completed fault phase. The preserved
payload journal reports `systemctl show` failing at14:38:26 with
`Transport endpoint is not connected`. The payload exited before receiving the
shared lock, and the supervisor then timed out at `transfer_lease`/`accept`.
Cleanup, original service identities, all declared evidence hashes and lock
release were verified previously; no historical terminal record is changed here.

The isolated payload must not assume access to the host system bus. A disposable
local Unix-bus disconnect reproduces the exact `systemctl` error and subsequent
listener timeout for the common CPU/RAM startup path, without any load or host
service access. This reproduces the transport dependency, not the precise host
D-Bus implementation: the local environment has no systemd PID1. No running
CloudLab experiment was inspected during this correction.

The minimal runtime change reads the payload's own native cgroup-v2 identity
from `/proc/self/cgroup`. It requires one unified entry, the exact UUID-owned
unit name and a valid directory under `/sys/fs/cgroup`, with no bus fallback.
Actual CPU/memory/swap/cpuset checks remain before lease receipt and any load.
The privileged supervisor still reads systemd's actual MainPID and authenticates
the Unix peer PID before transferring the same open-file-description flock.
`DynamicUser`, private networking/devices/tmp, AF_UNIX-only access, capability
restrictions, resource caps, runtime deadlines, BindsTo, ExecStopPost and the
independent recovery timer are unchanged. A missing/foreign hierarchy or limit
mismatch still blocks startup; no system-bus access is granted to the payload.

Regressions exercise both CPU/RAM paths with actual cgroup parsing/limit checks,
unavailable systemd inspection, mocked pressure, resource release and rejection
before lease transfer on unsafe limits. CI additionally runs a disposable root
service-context smoke: real DynamicUser/PrivateNetwork/AF_UNIX-only units inspect
their cgroups and receive the PID-authenticated flock. It verifies the duplicate
still holds the lock after the parent closes its copy and releases it on owned
unit shutdown. The smoke creates no CPU children, RAM mappings, experiment
metadata, lab traffic or service restart; it addresses only fresh fixture units,
with a15-second hard deadline and cleanup. Unprivileged environments skip it.

Local validation passes34 host-pressure tests, all170 lab regressions and194
infrastructure regressions (three local root-only skips). All three existing
host-pressure playbooks pass syntax checks. Real isolated-unit/flock results
are reported separately from local tests by the CI root smoke step. These checks
do not establish live experimental success or replace M2/M3 qualification.

After review/merge and separate staging approval, use the existing
`deploy-host-pressure.yml` procedure from the corrected checkout. The launcher
automatically hashes the reviewed worker/helper; no old-hash override is needed.
New CPU/RAM UUIDs require fresh admission, recovered locks, monitoring and a
confirmed window. Do not retry either pressure scenario or deploy this change
while another experiment is active. This PR performs no staging or experiment.

Reuse #101's host contract/profile, raw exporter validation and bounded
systemd/process/cron/pending/unresolved-run conflict checks. Admission requires
fresh probes of all three hosts, a nonsecret M1/M2/M3 coordination reference,
the mounted SSD, native node2 identity, fresh canonical CPU/RAM recordings from
node0 and exact hashes of the reviewed worker/helper/profile. Actual cgroup v2
CPU, memory, swap and CPU-set limits are verified before accepting payload
readiness. Unknown/mismatched limits fail closed.

The whole observation holds `/run/lock/aiops-lab-scenario.lock`, shared with
existing CPU/RAM/disk experiments and passive host collection. The owned
payload receives the **same flock open-file description** over a
UUID-owned Unix socket, authenticated against the load unit's actual PID.
It retains that descriptor through child teardown and RAM release. Thus loss
of the supervisor cannot release the mutex while pressure remains alive.
A forged peer cannot receive the descriptor. No SSH identity or key is added.
A different pending host experiment blocks admission. Known conflicts fail closed; no
conflict is stopped, rescheduled or deleted to get past the checks.
The unresolved legacy UUID from [the reconciliation](https://github.com/aliiios/aiops-pfs/pull/104)
still requires its separately approved archival disposition if present.

Every guard cycle checks normal app/exporter container identity, startup and
restart count, application health, active existing traffic, raw host sources,
boot/mount/CPU topology, source/profile hashes, memory reserves and swap changes.
Local CPU >85%, memory PSI `full avg10 >0.5` or `some avg10 >5`, payload
memory-limit/OOM/swap events or unhealthy/changed normal services abort the run.
Raw `/proc` and exporter observations are safety/source evidence and remain
distinct from canonical Prometheus samples. Check execution time is bounded
but adds latency to the nominal five-second guard cadence; it is not a hard
real-time guarantee. Hard cgroup limits and payload runtime are independent.

The payload runs as an isolated dynamic user without network access or write
access to normal service storage. Normal application/exporter/traffic services
are never stopped, restarted or reconfigured. Current regular traffic remains
part of the observed workload; no extra k6 generator is started. Its concurrent
app UUIDs are recorded. **M2 must review/exclude overlapping app windows from
healthy ground truth**, because host pressure may affect the application.
This cross-target plan is an explicit prerequisite, not an automatic label.
Uncoordinated administrators/external faults can bypass cooperative locks and
recognized signatures; operator scheduling confirmation remains necessary.

## Independent cleanup and immutable evidence

The asynchronous supervisor has `RuntimeMaxSec`, `KillMode=control-group` and
independent `ExecStopPost` recovery. Its unprivileged payload is a separate
bounded cgroup with its own deadline and `BindsTo` the supervisor. A separate
recovery timer is verified armed before baseline. A killed Python supervisor
does not leave an unlimited pressure process. Cleanup addresses only the
UUID-owned load unit and never attempts to repair/restart normal services.
Recovery can stop that owned load before reacquiring the mutex only after the
supervisor's main PID is gone; a live supervisor remains protected. Metadata
finalization is always under the shared lock.

The durable pending pointer stays under `/var/lib/aiops-host-pressure` until
payload-stop and service verification succeed. Normal phases are baseline,
ramp, fault, release and recovery. Catchable failures retain `complete=false`;
SIGKILL may leave a started event without a phase end, which stays incomplete.
Failure/signal recovery yields `failed_or_interrupted`; success requires all
phases and final guards. If recovery cannot verify safety, no completion is
published and the pending pointer remains for operator investigation.

Config, reviewed source/profile snapshots, UUID/UTC metadata, phase timelines,
raw-source/conflict observations, concurrent app UUIDs and `outcome.json` are
hashed into `evidence.json`. Completion is a single atomic, file/directory-fsynced
publication after verified cleanup. A durable completion journal permits replay
if interrupted just before publication. Once `run.finished.ndjson` is visible,
retries only clear external pending state; **all transferable files stay frozen**.
The M2 parser maps successful records to `done` and failures to `aborted`.
`qualified`, labels and partition assignments remain false/unassigned.

Transient timers do not survive a host reboot. Reboot removes the payload but
may leave pending metadata: no automatic resume or successful reconstruction
is claimed. After verifying no supervisor still holds the lock, separately
approved recovery can use:

```sh
sudo python3 -IB /usr/local/share/aiops-host-pressure/host_pressure.py recover --run-id UUID
```

Do not delete pending state, invent an end time or rewrite a published record.
An already completed run's recovery timer may remain armed until its deadline;
it becomes a no-op. Coordinate the cooldown rather than disabling other guards.
Host-loss, SIGKILL, real cgroup enforcement and actual recovery remain live
acceptance requirements; offline mocks do not establish them.

## Future operations after separate approval

Use a reviewed merged checkout. Stage only the dedicated assets; do not run
the generic scenario deployment over historical application wrappers:

```sh
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/deploy-host-pressure.yml \
  --limit node2 -e host_pressure_stage=true
```

After live prerequisite review and explicit execution approval:

```sh
: "${APPROVED_WINDOW_REF:?M1/M2/M3 coordinated window and app exclusions}"
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/launch-host-pressure.yml \
  --limit node2 -e host_pressure_launch=true -e host_pressure_window_confirmed=true \
  -e "host_pressure_coordination_ref=$APPROVED_WINDOW_REF" \
  -e host_pressure_mode=cpu -e host_pressure_cpu_percent=50 \
  -e host_pressure_baseline_s=600 -e host_pressure_duration_s=600 \
  -e host_pressure_recovery_s=600
```

For a separately approved RAM run, use `host_pressure_mode=ram` and
`host_pressure_ram_mib=8192`. Submit one run at a time. The playbook prints the
UUID and result path immediately; submission is not admission or completion.
Later read `journalctl -u aiops-host-experiment-UUID --utc --no-pager` and
`/srv/aiops/data/runs/UUID/run.finished.ndjson` without keeping a session open.

Fetch only finalized evidence to a fresh controller directory, then collect
canonical recording samples from trusted node0 before retention expires:

```sh
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/fetch-host-pressure.yml \
  --limit node2 -e host_pressure_run_id=UUID \
  -e host_pressure_handoff_dir=/tmp/host-pressure-source
python3 -B -m infra.ansible.files.host_pressure_handoff \
  --run-dir /tmp/host-pressure-source/UUID \
  --output-dir /tmp/host-pressure-canonical/UUID --s1-ssh-destination node0
```

Fetch reserves a fresh UUID directory before its first copy. Retry into a new
parent, preserving old files. Handoff writes a separate directory, never the
immutable producer bundle. It reuses #101's actual range-vector retrieval and
seven-metric coverage checks, verifies current producer expressions against
the snapshot and reports baseline/fault/recovery separately. Ramp/release are
excluded. Coverage failure, missing series and failed runs stay explicit.
M2/M3 must separately check SQL quality, rate-window settling, measured signal,
ground truth, cross-target exclusions and chronological eligibility. No import,
approval, dataset publication or scientific acceptance is automatic.

## Offline validation

```sh
python3 -B -m unittest discover -s tests/lab -p test_host_pressure.py -v
python3 -B -m unittest discover -s tests/infra -p test_host_pressure_handoff.py -v
```

Regression cases cover resource headroom, native/canonical identity, stale
probes, real cgroup-value parsing, private bounded payload arguments, mocked
CPU-child/RAM-page cleanup, service/conflict failures, shared locking, M2 parsing,
success/failure/signals, interruptions on both sides of terminal publication,
frozen retries and source-preserving canonical handoff. Payloads, systemd,
Docker and SSH are mocked. Ansible stage/launch/fetch syntax and existing
lab/infrastructure/metric-contract regressions are checked separately.
