# Incremental node2 experiment evidence for M2

Read-only node2 inventory: **2026-12-28 00:27:52 UTC**. PostgreSQL
qualification snapshot: **00:29:17.947942 UTC**, using M2's existing
`docs/m2/evidence/run-qualification-readonly.sql` in a READ ONLY transaction.
No runs were approved, imported or executed. Repository baseline:
`0be7f5f5ab1671727e44864e370054b7ee2bd853`.

## Reconciliation with PR #79 and M2

[PR #79](https://github.com/aliiios/aiops-pfs/pull/79) retains its immutable
174-completed-run snapshot. All **1,051 artifact hashes** in that manifest,
including k6 summaries, still match node2. Its 22 pending-import dispositions
are historical: M2's later qualification matrix covers the same 174 UUIDs
after import. They must not be treated as still pending based on #79 alone.

The current inventory contains **189 UUID directories: 179 completed, eight
failed/interrupted, one active healthy run and one legacy directory without
canonical start/finish metadata**. The completed inventory is 170
healthy_variable, one healthy_low_extended, three CPU, three RAM, one
container_failure and one validation-only CF6C. Thus five completed runs are
absent from both #79 and M2's 174-row matrix; all five remain absent from
`experiment_runs` at the new SQL snapshot. All target `s3.lab-api`.

| New completed UUID | Scenario | UTC interval on 2026-12-27 | Config SHA-256 | Existing feature windows |
|---|---|---|---|---|
| `216aa51b-be5a-4797-afb5-98d41a8a9986` | container_failure | 19:14:15.531769–19:31:49.829032 | `0ec1bc2a643a23f45178411ee09f67b0292230d7ea4cf6d910cde7f8c5ae76b0` | Whole run: 10 valid, 6 partial / 16 |
| `f2bd2a8f-2489-4e26-ba93-a043dc13fe26` | healthy_variable | 19:31:47–20:31:48 | `2d73981cede0cfb1898ebd0abef31c28883bea0065fac6bf90ef0b4d8e8f1f89` | 59 valid / 59 |
| `a65e3ca0-b65c-4585-8c34-d99e70297078` | healthy_variable | 20:31:54–21:31:54 | `88dd5f7ad09e7862fe7105f79cc5fd28c3ebe8585abcc3e0b91449d6e3c8eee2` | 59 valid / 59 |
| `987ce58d-b898-4b3d-9b2f-a62209d54023` | healthy_variable | 21:32:00–22:32:01 | `c412eeeb6da714c1f508efe2208c4f2575706af02c9e4f3af536b59e64b112b7` | 60 valid / 60 |
| `41087981-974a-415f-9fd1-7b65075bd52f` | healthy_variable | 22:32:06–23:32:07 | `8de5f372068ca249b404909d4da72f2d178632b33e1ed6625d563eb9cfd59ded` | 59 valid / 59 |

The manifest is authoritative for full hashes and intervals. All five saved
configurations match startup hashes; the container-failure finish hash also
matches. Every declared saved script/Compose fingerprint was checked.
The four healthy k6 summaries report zero failures and approximately 23,430
requests each. Their 237 valid one-minute feature windows do **not** establish
raw scrape coverage. SQL non-overlap counts use the imported run inventory;
the new runs are not yet present there. The first healthy run begins about
two seconds before container-failure cleanup finishes, but after its recovery
phase; preserve this overlap when M2 reconciles complete intervals.

## Completed container failure

`216aa51b-be5a-4797-afb5-98d41a8a9986` is distinct from CF6C. The source
marks it `completed`, exit 0, `exclude_from_ml=false`; that is a producer
claim, not M2 approval. Producer `profile=default` must not be copied over the
catalogue target's `lab_api` metric profile without contract review.

| Phase | Start UTC | End UTC | Recounted k6 attempts / transport failures | M2 feature quality |
|---|---|---|---|---|
| Baseline | 19:14:17.798100 | 19:19:17.878420 | 600 / 0 | 4 valid |
| Fault | 19:19:28.346677 | 19:24:28.422033 | 600 / 600 | **4 partial, 0 valid** |
| Recovery | 19:24:30.858957 | 19:29:30.936714 | 600 / 0 | 4 valid |

Original UTC dates are 2026-12-27. Transition gaps are unassigned.
Saved application snapshots show the same container/image running before,
exited during the fault, then running afterward with a new start time and
no OOM. Timeline records outage confirmation, restart, health restoration,
dedicated-traffic recovery and automatic cleanup. Independent recounts of
the timestamped `CF` observations in k6-summary.log match phase-results.json.
Global k6 totals are 2,101 requests, 602 failures (28.65%), zero dropped
iterations and p95 1.14 ms. Failure-phase response timing is not an available
application latency measurement; those requests fail to connect.

The timeline records healthy traffic resumed at 19:31:49.828294 UTC. Current
checks show healthy API response, the continuous k6 container running, no
pending recovery record and no listed scenario lock owner. No active fault
process was observed. The partial fault windows must remain partial:
missing application series during an outage are not zero-valued features.
This run supplies application outage evidence, but not four valid anomalous
feature windows for an existing complete-feature classifier.

## Missing experimental coverage

M2's [qualification proposal](../m2/j10-qualification-20261227.md) remains a
historical proposal, not a frozen split or authorization. These later runs
cannot retroactively fill its earlier validation partition.

| Coverage | Current evidence / remaining gap |
|---|---|
| Healthy | Four new candidates; feature availability measured, raw scrape coverage and approvals pending |
| CPU/RAM | Counts unchanged. Under M2's proposed three repetitions per scenario/partition: two more CPU in each evaluation partition, two RAM in validation and one RAM in test; collecting now requires revised chronological boundaries |
| Application outage | One new completed run; qualification and handling of partial fault features pending; no repeated evaluation lot |
| Network degradation | No completed run in the node2 inventory; no deployed reusable scenario/playbook found in the inspected paths |
| Disk saturation | No completed run; PR #83 is an open documentation proposal, and main/node2 contain no deployed disk launcher |
| Host-profile labels | Completed sources target `s3.lab-api`; host-target annotation and M3 disk forecast dataset remain missing |
| Validation-only | CF6C `88cf4ab0-130c-464b-80b0-e3dc54e69e1e` remains excluded; no approval implied |

Retain the historical provenance gaps recorded by #79: five legacy healthy
runs lack per-run snapshots/startup hashes, the legacy CPU lacks its startup
hash, and the extended low-load run lacks its saved workload script. This
increment repairs none of those gaps.

## Later asynchronous launch assessment

No experiment is declared ready for immediate launch from the current
versioned playbooks. `infra/ansible/deploy-scenarios.yml` on main stages and
validates CPU/RAM files; it is **not an asynchronous launch playbook**. The
node2 Ansible directory is absent/empty; controller playbooks are the source.

| Candidate | Existing safety mechanisms | Readiness / required next step |
|---|---|---|
| CPU repeat | node2-only guard, shared flock, 1 CPU/256 MiB application check, bounded injection, cleanup trap, dedicated bounded k6, pauses/resumes healthy traffic | Closest candidate alongside RAM. Deployed wrapper differs from main; reconcile reviewed version, verify fresh metrics and recovery readiness, then use a reviewed bounded asynchronous Ansible launch procedure |
| RAM repeat | Shared lock, cgroup/swap/OOM cutoff checks, bounded allocation/injection, cleanup confirmation, dedicated k6 and traffic pause/resume | Same version drift; repeat preflight with live memory/swap/event values before authorization. No current numeric memory headroom claim from this audit |
| Container-failure repeat | Prior successful run, recovery guard and phase/k6 evidence | Local implementation is uncommitted in `feat/m1-container-failure`; not a reviewed main launch playbook. Reconcile/preserve files and verify rollback before proposing another run |
| Network degradation | No validated reusable implementation identified | Blocked: requires an isolated lab-specific implementation and independently verified automatic rollback; never apply host-wide network disruption |
| Disk saturation | Local proposal and PR #83 documentation | Blocked: no reviewed reusable asynchronous playbook in main; verify disposable storage, hard capacity limits, abnormal cleanup and M3 signal before proposing execution |

The deployed CPU/RAM Python workers match main, but both shell wrappers have
extra pending-recovery guards and different hashes. See readiness.json.
Do not overwrite those guards with the older main deployment playbook.
The historical `aiops-exp4-ram-5eb08ed8.service` is failed/inactive: no active
fault is implied, but its cause and any scheduling intentions require review
before another collection. No scenario timer was listed. Continuous traffic
must be paused by the runner, never allowed to overlap fault collection.
At this snapshot, active healthy UUID is
`83e5b1b0-1d20-436a-bbba-2e30eb85f5c6`; eight interrupted directories and the
legacy `ad39e3fc-4a61-4342-9b0b-4b6a662692b5` are retained for exclusion/audit.
The separate issue #3 lab-to-core isolation gap (PR #86) also remains open.

## Evidence validation and reproduction

[Incremental manifest and supporting evidence](scenario-evidence/2026-12-28/)
include five completed records with hashes, original phase events, k6 summary
statistics, all 189 inventory classifications, eight read-only SQL rows and
small parsed application/phase snapshots. Bulk logs stay on node2 at
`/srv/aiops/data/runs/<uuid>/`; artifact digests refer to their original bytes.

Validation checked 174 baseline UUIDs and 1,051 unchanged baseline hashes,
five startup/config hashes and all saved script fingerprints, three
independent k6 phase recounts, all eight SQL rows and the 179=174+5 completed
inventory reconciliation. No model eligibility or per-run approval follows.

```sh
cd docs/m1/scenario-evidence/2026-12-28
sha256sum -c SHA256SUMS
```

To reproduce qualification, pass this manifest's `.runs[]` fields
`run_id,target_id,start_utc,end_utc,phases` as `runs_json` to the unchanged M2
`docs/m2/evidence/run-qualification-readonly.sql`. Use its READ ONLY
transaction and preserve the snapshot time. Reconcile overlaps against the
complete source inventory before approval, then coordinate import, feature
qualification and revised scientific partitions with M2/M3.
