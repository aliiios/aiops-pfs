# Passive healthy host observation and M2 evidence handoff

Implements collection for the gaps in [PR #100](https://github.com/aliiios/aiops-pfs/pull/100).
Supports `s1.host`/node0, `s2.host`/node1 and `s3.host`/node2 through Ansible.
This PR implements and tests tooling only: **no staging, collection, artificial
load, fault, service restart, mount change or dataset assignment was executed**.

## Collection versus qualification

Each host observes its existing legitimate workload. The collector launches no
load generator, stops no existing traffic and changes no exporter, firewall,
application or database service. It holds the existing scenario flock to exclude
cooperating faults, checks for known conflicts and samples the local exporter.
Default duration is 3,600 seconds, configurable from 900 to 21,600 seconds;
15-second cadence follows the current host contract. Bounds are operational
limits, not a new M3 minimum observation-duration requirement. Worker CPU is
capped at 10% of one core, memory at 128 MiB, with a runtime/stop deadline and
at least 1 GiB available space required for evidence. Observation has nonzero
measurement overhead; it is not an artificial stress workload or a zero-overhead claim.

The unphased `healthy_variable` scenario records the intended maintenance-free
observation, **not an approved healthy label**. M2's completed-run schema is
retained: UUID, target, UTC start/end, positive duration, status, exit code and
matching config hash. No `normal` ground truth, dataset partition or approval
is produced. A completed observation can still fail canonical coverage or M2's
SQL quality/provenance/approval gates. M2/M3 own qualification and splits.

Data stays in a separate private `/srv/aiops/data/host-runs/<uuid>` root on each
host. Existing app runs and M1/M2 synchronization remain unchanged; the tool
neither writes the receiver inbox nor emits a synchronization-complete marker
or runs an importer. All three hosts get distinct UUIDs even when observed
concurrently. New target/partition counts and boundaries require M2/M3 agreement.

## Conflict admission and evidence

Launch requires explicit execution approval, a coordinated maintenance-free
window and a nonsecret coordination reference. Before any submission, Ansible
streams a read-only probe to **all three hosts**. Receipts must be conflict-free
and fresh within 120 seconds when the selected host starts. Each receipt must cover
the requested duration plus 120 seconds of startup/finalization slack; a shorter
or legacy receipt cannot admit a longer observation. Hostname, mounted
SSD, contract snapshot, all required source metric families, supervised unit identity and target identity
are checked before a run is admitted. Unknown or unfinished prior host observations
must be reconciled rather than overwritten.

During collection the selected host checks on every sample:

- Known fault/recovery/maintenance units and queued jobs, including core service
  restart jobs. Match unit names (including decoded systemd escapes), not display
  descriptions: idle boot services mentioning shutdown are not running faults.
- Fault-named slices are idle only with verified zero tasks, no cgroup processes
  and recursively unpopulated cgroups. Active/exited fault services still block
  because their effects can outlive their process.
- A waiting conflict timer is idle only if its trigger units are inactive with
  no surviving processes and both available numeric D-Bus clock deadlines are
  beyond the remaining observation plus 120 seconds. Due/overdue timers, unknown
  deadlines, queued starts and active triggers block. Timer names cannot conceal
  a fault-named trigger. Timers and services are never stopped or rescheduled.
- The sole unattended-upgrades exception is its exact root-owned, non-writable
  shutdown-waiter script, run by the expected Python executable with only
  `--wait-for-signal`, matching the active service MainPID and sole cgroup process.
  An upgrade process, additional child, changed arguments or uncertain inspection
  still blocks. The process scan applies the same proof; no generic name/flag
  exemption is used.
- Known process signatures, matching cron entries and pending disk/release/
  Prometheus recovery markers. Process arguments/cron contents are inspected but
  not retained: evidence contains only unit/path/PID findings, never credentials.
- Unfinished fault or ambiguous run metadata in the existing run root, boot/mount
  identity, free evidence-storage reserve and the staged producer/contract hash.

Ordinary timers are classified by their verified names and trigger identities
before comparing volatile waiting/running states. Known or hidden conflict timers
retain strict state/deadline checks; unknown triggers/load changes remain blocked.
See the [31 December timer diagnosis](healthy-host-timer-inspection-20261231.md)
for preserved evidence and the node0/node2-only retry procedure.

Unreadable state, inventory races, missing tools (including `busctl`) and malformed
inspection results fail closed. Direct conflict-check callers without an explicit
horizon retain the six-hour maximum plus 120-second lookahead.

Findings or probe errors abort collection and yield an interrupted/failed record.
PR #100 found the node2 UUID `ad39e3fc-4a61-4342-9b0b-4b6a662692b5`
without startup metadata. If still unresolved, it intentionally blocks admission;
reconcile with the producer/M2 rather than deleting evidence to pass the guard.

No conflict is automatically stopped, rescheduled or cleaned up. Regular existing
traffic and approved normal workload activity continue. The selected host's
scenario lock prevents cooperating local faults; a coordinated window must also
exclude cross-host maintenance. For single-host observations, the other hosts
are probed at admission, not continuously over server-to-server SSH. No new
management keys or trust paths are installed on the hosts.

This verifies **known checked surfaces**, not the absence of every possible
manual, provider or external action. An arbitrary administrator can bypass locks,
brief activity between probes can be missed, and unknown cron wrappers may not
match known signatures. The owner must review the real schedule, maintenance
record and coordination reference. M2/M3 must reject unsupported healthy claims;
the tool never promotes a clean probe into scientific ground truth.

## Preserved records and completion

The root-owned profile snapshot contains the unchanged v1 contract, seven host
recording expressions and original-source fingerprints. Its exact deployed hash
must match the launcher's reviewed checkout; configuration, target mapping and
sample semantics cannot silently drift.

The run records its actual supervisor properties (unit/PID, CPU, memory, runtime and kill mode) in the hashed configuration, plus `config.json`, `profile.json`, `run.started.ndjson`, raw
`source-samples.ndjson` and `conflict-checks.ndjson`. CPU idle counters, available/
total RAM, `/srv/aiops` available/total bytes, configured-interface receive/
transmit/error counters and boot time provide source evidence for all seven
required host recordings. These are explicitly raw exporter counters/gauges;
they are never renamed to canonical ML series or used to fabricate labels.

After final checks, completion has a single publisher under the scenario lock.
Evidence hashes are finalized first; a private temporary file is flushed/fsynced,
atomically renamed and its parent directory fsynced. A published terminal record
is never overwritten. Failure/signal paths publish only `failed_or_interrupted`.
Systemd's independent ExecStopPost marks an unfinalized observation interrupted
if the main process is killed, without generating a provisional failure before
normal success. Cold host/systemd loss or a conflicting lock can prevent the
post-step; preserve the unfinished run, inspect the journal/source timestamps
and recover explicitly when safe. Do not invent an earlier end time or treat
that record as eligible training data.

## Proposed operations after separate approval

All commands below are future procedures; none was executed against a server
for this PR. Start with a reviewed merged checkout. Staging refuses existing
collection directories with conflicting ownership or symlinks, and installs no
service or timer. Do not restage the profile during an active observation.

```sh
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/deploy-healthy-host.yml \
  -e healthy_stage=true
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/collect-healthy-host.yml \
  -e healthy_collect=true -e healthy_window_confirmed=true \
  -e healthy_coordination_ref=coord-window-reference -e healthy_duration_s=3600
```

`--limit node0`, `node1` or `node2` selects the observed target; all-host conflict
probes still run. Submission returns immediately with UUID, target, duration and
result path; it neither waits nor polls. Runtime preflight can reject a submitted
job, so unit submission is not proof of successful admission/completion. Ansible
check mode cannot prove live collection or compatibility. Later use read-only
`journalctl -u aiops-healthy-host-UUID --utc --no-pager` and the final metadata.

If an unfinished observation needs explicit interruption finalization, only
inside a separately approved recovery window and after verifying no collector
still runs, invoke the same worker `interrupt --run-id UUID`. It acquires the
shared lock, preserves an existing final record and never marks recovery successful.

## Canonical coverage and handoff to M2

After completion, fetch one run from its host to a private controller directory
**outside Git**, then prepare the canonical evidence before TSDB retention expires:

```sh
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/fetch-healthy-host.yml \
  --limit node0 -e healthy_run_id=UUID -e healthy_handoff_dir=/tmp/host-handoff
python3 -B -m infra.ansible.files.healthy_host_handoff --run-dir /tmp/host-handoff/UUID \
  --s1-ssh-destination node-0
(cd /tmp/host-handoff/UUID && sha256sum -c SHA256SUMS)
```

The S1 destination is configurable with `--s1-ssh-destination` (default
`node0` for compatibility); use the controller's verified alias, such as `node-0`,
or `rssp@node-0`. This selects transport only; the remote endpoint must still be
node0. Existing trusted SSH configuration/known host keys are required; strict
host-key checking stays enabled. Arbitrary SSH options/commands are rejected.

Before its first fetch, the playbook exclusively reserves a new mode-0700 UUID
directory on the controller. Any existing file, directory or symlink at that
UUID fails without replacing archived files, including a partial prior fetch.
If fetch or handoff fails, preserve that directory and retry into a **fresh
parent**, for example `healthy_handoff_dir=/tmp/host-handoff-retry2`, retaining
the same source UUID. Do not remove archived files or use force/overwrite to
bypass the guard. Interrupted preparation may leave partial analysis outputs;
refetch original source-only evidence into the fresh parent before recollection.
The exclusive reservation also rejects concurrent attempts at the same path.

Fetch and handoff do not launch a collector, import data or assign labels. The
helper verifies M2 parsing, UUID/target/config and evidence hashes, then streams
seven bounded read-only requests through existing management SSH to node0's
loopback Prometheus. Range-vector instant queries preserve **actual recording
sample timestamps**, not resampled query_range values. Maximum query span is
22,000 seconds. Retained loaded host-rule expressions must match the snapshot
(after whitespace/matcher-order normalization); missing/ambiguous/mismatched
series fail or produce explicit insufficient-coverage results.

Coverage uses full UTC `(t−60s,t]` windows entirely within the run. Expect four
samples per metric/window; reject non-finite values, cap contributions at four,
require ≥95% for every metric and at least three usable samples in each window.
An empty range vector has zero observed samples, never synthetic zero metric
values. `canonical-samples.json` retains exact queries/values; `handoff.json`
records counts, producer identity, guard cadence/clearance and technical pass/fail.
Checksums and reports are atomic. Existing or partial handoffs are preserved:
recollection requires a fresh copy of the original source-only bundle.

`qualified` is always false and approval is pending M2/M3, even on a technical
pass. SQL valid/nonoverlapping window quality, whole-interval fault absence,
held-out status and external approval remain independent checks. Share the
verified bundle through the existing approved team channel; M2 owns stable
staging/import and approval. No transfer/import into M2 services is automatic.

## Offline validation and remaining acceptance

```sh
python3 -B -m unittest discover -s tests/infra -p test_healthy_host.py -v
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/deploy-healthy-host.yml --syntax-check
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/collect-healthy-host.yml --syntax-check
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/fetch-healthy-host.yml --syntax-check
```

Tests cover every host target and M2 parser compatibility, config hashes, failure/
signal completion, atomic single publication and repeated cleanup, source-family
requirements, conflicts, profile drift, tampered bundles, exact canonical sample
coverage, immutable checksummed handoff and absence of load/service-mutation commands.
The [29 December guard check](evidence/healthy-host-admission-20261229.json)
streams the candidate into memory over management SSH without installing it or
starting collection. For a 3,600-second observation plus 120 seconds, node0/node1
have no known findings; node2 still reports the unchanged legacy UUID. Regression
fixtures retain the earlier three-node boot/waiter/slice/timer observations; tests
also cover due/unknown timers, active faults, queued jobs, populated/unreadable
cgroups and unchanged historical records. Local validation: 31 healthy-host tests pass; the infrastructure suite runs 127
tests with 2 environment-dependent skips, and all 70 lab compatibility tests pass.
The deploy/collect/fetch and host-pressure launch playbooks pass Ansible syntax
checks. These checks are not deployment or healthy-run qualification. Legacy archival/disposition still requires producer/M2
approval; this change adds no exemption and edits/moves no historical data.

Live installation, conflict-schedule completeness, full-duration observation,
SIGKILL/host-loss recovery, clock alignment, canonical coverage and M2 qualification
remain unverified. No actual run, dataset partition or qualified host evidence is
created by these offline tests.
