# Healthy-host timer inspection diagnosis — 31 December 2026 UTC

Read-only diagnosis against merged main `74bdbf54`. No timer, service, staged
worker, historical record or database was changed. Node1 must not be repeated.

| Host | Preserved run | Actual UTC interval | Terminal result |
| --- | --- | --- | --- |
| node0 / s1.host | `dc715e8e-79a2-43e5-8f9a-d7d2d51c12ce` | 19:20:11.344915–20:10:04.049498 | failed/interrupted; replication timer inspection uncertain |
| node2 / s3.host | `d1057711-a6f2-495b-881a-e1c478d70b39` | 19:20:11.974547–19:40:13.875675 | failed/interrupted; sysstat timer inspection uncertain |
| node1 / s2.host | `bb4f1f42-4adc-47dc-a13a-33d19c344e12` | 19:20:10.997524–20:20:13.502323 | completed, exit0; qualification remains M2/M3's decision |

## Finding and bounded correction

At23:02–23:04 UTC both reported timers were loaded/active/waiting; their
trigger services were inactive/dead, MainPID0 and no control group. Node0's
`aiops-m2-replication.timer` triggers `aiops-m2-replication.service`; node2's
`sysstat-collect.timer` triggers `sysstat-collect.service`. Neither timer nor
trigger name matches the existing fault/maintenance policy. Ordinary backup
replication and system accounting are existing workload, not newly exempted
known faults. Future qualification must still account for observed workloads.

The guard inspects every active timer to detect fault-named triggers. Its
comparison of `list-units` against a later `show` ran **before** classification.
An ordinary timer changing waiting→running therefore became
`inspection_uncertain`, even though neither identity is a conflict. Replaying
both live identities with that transition fails the original guard and passes
the correction. Relevant timers still require consistent states, idle trigger
processes and deadlines beyond the duration+120s horizon; active/unknown
conflicts continue to fail closed. Unknown triggers, load-state changes and
unreadable properties also block. No timer-name allowlist or generic retry was
introduced; the legacy UUID protection and terminal publication are unchanged.

The two preserved failures coincide with timer boundaries. Historical records
contain only `inspection_uncertain`, not the caught exception or both unit
snapshots; narrow systemd-manager journal queries returned no entries. The
state race is a confirmed code defect and consistent with these failures;
the precise historical exception cannot be proven retrospectively. No genuine
fault conflict was established for either reported timer.

## Preserved evidence and current readiness

[Checksummed evidence](evidence/healthy-timer-inspection-20261231/evidence.json)
and [SHA256SUMS](evidence/healthy-timer-inspection-20261231/SHA256SUMS) retain
UUIDs, UTC boundaries, config hashes, terminal/evidence fingerprints, declared
bundle hashes, timer properties, installed/candidate hashes and read-only probes.
All three terminal evidence hashes and every declared artifact hash verify.
Initial/final fingerprints match; historical files were read with `O_NOATIME`.
Failed records remain failed and excluded; there is no retroactive healthy label.

Staged probes at23:05 UTC and in-memory candidate checks at23:06:48–23:06:52 UTC
pass a3720s horizon on all nodes. Locks are free, no unfinished host observations
exist, NTP is synchronized, `/srv/aiops` is mounted with >439GB available per
host, profiles match repository source hashes, and all10 raw source families
for the seven canonical host metrics are available. Installed worker SHA remains
`22fd1fa40e28ca7a82578fba32feacf2014cd468763153db487bf08549626fa6`;
the candidate was evaluated only in memory, never installed.

Prometheus's existing binding is127.0.0.1:9090 on node0. The retained query
results show all21 host/metric pairs with actual recording timestamps about
10.55s old (`timestamp(aiops:METRIC{target_id=~"s[123][.]host"})`),12/12 UP targets,
19 healthy recording rules and three healthy M4 alerts. Instant-query evaluation
timestamps are not exporter sample timestamps; this is point-in-time recording
availability, not an hour-long scrape-coverage or scientific qualification claim.

## Validation and future node0/node2-only relaunch

34 collector tests and163 infrastructure tests pass (three local infrastructure
skips). All165 offline lab compatibility tests pass when local test sockets are
permitted and the existing M2 dependencies are available. Both healthy-host
Ansible playbooks pass syntax checks. No live experiment was used as a test.

**Gates:** review/merge this correction, explicit staging approval, a new confirmed
M2/M3 maintenance-free window, and fresh readiness checks. These checks expire;
23:05/23:06 receipts cannot authorize a later launch. Preserve the prospective
host protocol,660s embargo and existing held-out lab-api boundaries. Use new UUIDs;
never reuse/alter the failed directories or repeat node1.

After those gates, from the reviewed merged checkout (commands not executed):

```bash
# Approved file staging only on the two failed hosts; no timer changes.
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/deploy-healthy-host.yml \
  --limit 'node0:node2' --private-key ~/.ssh/project1 \
  --ssh-common-args='-o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o UpdateHostKeys=no' \
  -e healthy_stage=true

# Fresh read-only checks on all hosts. Also reconcile unfinished host observations,
# lock ownership, mounted storage, NTP and seven live canonical metrics as above.
ansible -i infra/ansible/inventory.ini aiops --private-key ~/.ssh/project1 \
  --ssh-common-args='-o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o UpdateHostKeys=no' \
  --become -m ansible.builtin.script \
  -a 'infra/ansible/files/healthy_host.py probe --duration-s 3600 executable=/usr/bin/python3'

# Supply the actual newly agreed reference; the shell refuses a missing value.
# The playbook repeats all-three-host probes immediately before submission.
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/collect-healthy-host.yml \
  --limit 'node0:node2' --forks 2 --private-key ~/.ssh/project1 \
  --ssh-common-args='-o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o UpdateHostKeys=no' \
  -e healthy_collect=true -e healthy_window_confirmed=true -e healthy_duration_s=3600 \
  -e "healthy_coordination_ref=${HEALTHY_COORDINATION_REF:?set the confirmed M2/M3 window reference}"
```

Submission uses the existing bounded `systemd-run --no-block` units and returns
immediately with new UUIDs/evidence paths. Allow60 minutes plus up to120s of
runtime slack and30s stop allowance. No scheduler, timer suppression or polling
is required. Inspect later, using the returned host and UUID:

```bash
ssh NODE sudo -n journalctl -u aiops-healthy-host-UUID --utc --no-pager
ssh NODE sudo -n cat /srv/aiops/data/host-runs/UUID/run.finished.ndjson
```

Ansible admission receipts cover all three hosts even though only node0/node2
are selected for collection. A new conflict cancels submission; preserve evidence
and coordinate another window rather than disabling ordinary or maintenance timers.
