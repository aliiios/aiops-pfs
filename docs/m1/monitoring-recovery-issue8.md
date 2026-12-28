# Issue #8: monitoring recovery, isolated failure procedures and resource use

Source baseline: `0be7f5f5ab1671727e44864e370054b7ee2bd853`.
This documents safe implementation and measurements for
[issue #8](https://github.com/aliiios/aiops-pfs/issues/8). Only read-only
measurements and local offline tests were run for this change. No exporter
was restarted, clone deployed, failure injected or monitoring rollback run.

## Acceptance inventory

| Requirement | Available implementation/evidence | Remaining live proof |
|---|---|---|
| Clean startup | Disposable clone provision/audit procedure; existing baseline and M2 deployment evidence reused | Approved cold start of the isolated clone, with UTC readiness and fresh samples |
| Exporter recovery | One-exporter, one-host procedure; exclusive shared lock, endpoint and fresh central scrape gates, same-container restoration on error | Approved node-exporter/cAdvisor restart and measured interruption/recovery |
| Monitoring failure on a clone | Dedicated bounded Prometheus/exporter clone, with internal network and independent disposable TSDB | Approved stop/recovery of clone monitor and volume continuity evidence |
| Resource overhead | Read-only cgroup collector and three retained 30-second host observations | Representative matched workload comparison on the clone; no production monitoring-disable baseline |
| Negative network test | Disconnect/reconnect only the clone exporter; require observed `up=0` and restored `up=1` | Approved exercise and retained UTC evidence; this does not validate all host ACLs |
| Recovery/DR runbook | Existing #72 snapshot procedure reused; explicit guarded rollback wrapper and M2 backup/restore references | Joint M1/M2 replay and qualification decisions; full-platform DR is not claimed |

M1 owns node0 monitoring and the exporter/clone procedures. M2 owns ETL,
PostgreSQL, cursor/replay semantics and database restoration. Clone target
`clone.exporter`, environment `validation-only`, is not in the production
Prometheus inventory or M2 catalogue. No clone evidence is approved for ML.

The authoritative host mapping remains `infra/ansible/inventory.ini`:

| Host | Private address | Relevant services/storage | Fault scope |
|---|---|---|---|
| node0 | 10.10.1.1 | Stable Prometheus/blackbox/exporters, M4 services, M2 PostgreSQL/ETL; TSDB `aiops-s1_prometheus_data` | Read-only for this work; no production fault |
| node1 | 10.10.1.2 | Analysis host and exporters; M2 backup replica | Read-only for this work; no production fault |
| node2 | 10.10.1.3 | Lab application/exporters; proposed independent clone TSDB | Only the explicitly approved clone may receive these future fault exercises |

Before a future action, refresh service identity, health, free space, cached
images, active incidents and scheduled work. Coordinate any exporter downtime
with M4 because the deployed alert pipeline can send real notifications.

## Reused recovery evidence

The approved #72 deployment on node0 reloaded successfully at
**2026-12-28 01:15:20.281914 UTC**; verification at **01:15:57 UTC** found
11 healthy targets, all three healthy M4 alert rules and Alertmanager
`http://alertmanager:9093/api/v2/alerts`. Prometheus container
`92659853abc091dcdedd68b36faed5a1a13e2dba75dd5383ca9172526bdca9e8`,
start time and `aiops-s1_prometheus_data` volume remained unchanged.
Snapshot `snapshot-0l32wu2a` passed checksum verification and no pending
transaction remained. API/source gauges were both 1 with `s1.aiops-api`
attribution. [Selected original evidence](evidence/issue8-20261228/pr72-reused.json)
is reused; no reload was repeated. This is successful configuration reload
evidence, not exporter restart, cold boot or executed rollback evidence.

M2's existing `docs/m2/PROGRESS.md` reports recovery after an earlier
Prometheus loss: six windows, 24 feature rows, 18 valid and six partial.
That reported 75% recovery interval must not be called healthy coverage ≥95%.
M2's retained
`docs/m2/evidence/restore-offsite-20261226T210000Z-1846003.json` records a
workstation-isolated restore with matching tables/cursors/grants, RPO
1,315.519 seconds and RTO 10 seconds for that simulation. These results are
not new node0 failure tests or a platform-wide DR guarantee. Reuse
`docs/m2/backup_restore.md` rather than rerunning or duplicating M2 restores.

## Measured resource use

The collector was streamed into memory over the existing authorized SSH
connection, without installation or server files. It read container identity,
cgroup-v2 CPU usage counters and memory counters twice, approximately 30
seconds apart. All expected monitoring containers retained the same identity
and start time; no expected component was missing or invalid.

| Host | UTC observation on 2026-12-28 | CPU as % of host capacity | Working set as % of host RAM |
|---|---|---:|---:|
| node0 | 01:30:11–01:30:41 | 0.151575% | 0.180801% |
| node1 | 01:30:11–01:30:41 | 0.042731% | 0.032769% |
| node2 | 01:30:11–01:30:41 | 0.049554% | 0.041615% |

Each host exposes 32 logical CPUs. CPU cores are delta `usage_usec` divided
by the per-container monotonic elapsed microseconds; host capacity percent
divides those cores by 32 and multiplies by 100. Memory working set is
`memory.current - inactive_file`, bounded below by zero, divided by host
MemTotal. It is not RSS or a memory-growth measurement. Node0 includes
Prometheus, blackbox, node-exporter and cAdvisor; node1/node2 include the two
exporters. ETL is reported separately, outside the monitoring total.

These are bounded observations under the existing workload, **not causal
overhead, peak or p95 measurements**. They omit monitoring performed outside
the enumerated containers and require a matched baseline before overhead
acceptance can be claimed. Missing/reset/recreated samples are invalid and
never silently zero-filled. Original counters, UTC bounds, denominators and
collector SHA-256 are in the three `*-usage.json` evidence files. The
observation was not repeated after the later session continuation.

## Reusable Ansible procedures

Run from a reviewed checkout. Default audit/measurement modes change no
services. Ansible may transfer a temporary runner; the live observations
above instead used Python stdin and installed nothing.

```sh
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/measure-monitoring.yml \
  -e measurement_seconds=30
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/recover-exporter.yml \
  --limit node2 -e exporter_service=node-exporter
```

After a separate authorization, the restart procedure accepts exactly one
host/exporter and retains its image/container/mount identity. It uses the
same exclusive scenario lock as controlled lab experiments. It checks the
local metrics endpoint, attempts `docker start` of the same container after
failure, and reports failure even if restoration succeeds. A delegated node0
query requires `timestamp(up == 1)` newer than the procedure's end time.
No image pull, container recreation or volume deletion is performed.

```sh
# Future authorized exercise only; not executed for this PR.
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/recover-exporter.yml \
  --limit node2 -e recovery_action=exporter-restart -e exporter_service=node-exporter \
  -e recovery_execute=true
```

For the isolated clone, `monitoring/recovery/compose.yml` uses project
`aiops-recovery-clone`, internal network `aiops-recovery-clone_isolated` and
volume `aiops-recovery-clone_data` explicitly labelled with that purpose.
There are no published ports, host PID/network namespaces, Docker socket,
production data mounts, ETL, database or Alertmanager notifications. Limits
are 0.5 CPU/256 MiB for Prometheus and 0.25 CPU/64 MiB for the exporter.
Retention is bounded to 1 hour/20 MB; this is not a hard filesystem quota.
Only the clone's configuration file is mounted read-only from its own path.

The runtime guard rejects production volumes, extra networks, host namespaces,
privileged/device access, published ports and unbounded resource settings.
Network recovery reconnects the exporter with its DNS alias. Both fault
paths restore in `finally` and check the same container/image/storage plus
healthy scrape state. SIGINT/SIGTERM attempt restoration; SIGKILL, daemon or
host loss still require explicit recovery. Async execution is bounded to
240 seconds. A separate administrative change can bypass application locks;
coordinate a maintenance window and check scheduled work before authorization.

Recovery requires a sample timestamp newer than restoration start: an old
`up=1` retained in the clone TSDB cannot pass. UTC fault/recovery events and
the observed recovery duration include the wait for that fresh sample.
`fault_seconds` is the configured hold after observing the fault, not the
entire measured outage duration.

```sh
# Future approved setup/exercises only; not executed for this PR.
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/monitoring-clone.yml \
  --limit node2 -e clone_action=prepare -e recovery_execute=true
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/monitoring-clone.yml \
  --limit node2 -e clone_action=clone-monitor-failure -e fault_seconds=10 -e recovery_execute=true
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/monitoring-clone.yml \
  --limit node2 -e clone_action=clone-network-negative -e fault_seconds=10 -e recovery_execute=true
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/monitoring-clone.yml \
  --limit node2 -e clone_action=clone-rollback -e recovery_execute=true
```

The later read-only prerequisite check at **09:53:23 UTC** found no clone
directory, volume or network. node-exporter was cached, but Prometheus
v3.17.0 was **not cached on node2**. Image preparation therefore needs separate
approval before setup; the procedure never pulls. Setup refuses pre-existing
clone resources instead of adopting them. Inspect partial setup manually;
never delete evidence or volumes to bypass those guards. Reuse an existing
valid clone through `clone-audit` or `clone-rollback`, not a second prepare.

## Monitoring rollback and joint DR plan

Production monitoring rollback reuses the merged #72 deployment helper,
including snapshot hashes, candidate validation, the named TSDB volume,
manual SIGHUP evidence and fresh scrape checks. The wrapper requires explicit
execution approval and an exact existing snapshot basename:

```sh
# Future authorized recovery only; not executed for this PR.
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/rollback-monitoring.yml \
  --limit central -e prometheus_restore=snapshot-0l32wu2a -e recovery_execute=true
```

That snapshot predates M4 integration: restoring it retires the API scrape,
incident group and Alertmanager discovery, returning to ten targets and 12
recording rules. Coordinate notification/incident visibility with M4. A
failed or interrupted restore keeps the pending marker for investigation.
Never run Compose down, remove the TSDB volume or alter PostgreSQL to repair
a monitoring configuration issue.

For a future joint exercise: preserve UTC phases and inventory; verify clone
isolation and storage identity; observe the bounded loss; restore the exact
same resources; verify fresh scrapes/cursors; and let M2 assess replay,
missing/partial quality and dataset exclusions. M2 restoration uses its own
isolated database/volume procedure. Do not induce faults on production S1/S2.
Use a fixed workload on the clone for a later baseline/enabled resource
comparison. The existing issue #3 host segmentation gaps remain separate.

## Offline validation and evidence integrity

Offline tests cover mutation gates, exclusive locks, clone ownership and
isolation, resource limits, production-volume rejection, endpoint/recovery
behavior, reconnect alias, interruption cleanup and correct CPU/memory units.
All four playbooks pass syntax checks; clone Compose and Prometheus config
pass offline validation. CI includes the recovery tests and clone config
validation. No test executes a real restart or fault.

Evidence `SHA256SUMS` covers the retained resource observations, reused #72
result, clone prerequisites and source fingerprints. Verify it in
`docs/m1/evidence/issue8-20261228`. Source fingerprints identify exactly the
collector used for the observations and the existing M1/M2 evidence sources.
Issue #8 remains open for review, approved live exercises and the matched
workload comparison; the new procedures alone do not satisfy those live criteria.
