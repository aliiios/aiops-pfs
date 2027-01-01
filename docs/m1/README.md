# M1 infrastructure documentation

Documentation entry point for [Issue #9](https://github.com/aliiios/aiops-pfs/issues/9).
Baseline: merged main `d11600d93e2e64729118ce81dfd9e6577f70d0c7`;
status checked on **2026-12-28**. This index reuses the existing procedures
and evidence. A merged implementation, an offline test and a successful live
operation are separate states. Historical measurements retain their original
UTC intervals; this PR performs no new server operation.

## Reading and installation route

1. [Installation and handoff](installation.md): prerequisites, bootstrap order,
   owners and acceptance gates.
2. [Architecture diagrams](architecture.md): host boundaries, service flow and
   evidence lifecycle.
3. [Network ADR](adr-network.md): implemented bindings, tradeoffs and unresolved
   segmentation decisions.
4. [Individual contribution report and demo route](individual-report.md).

## Existing operational procedures

| Operation | Authoritative guide | Boundary |
|---|---|---|
| S1 PostgreSQL / ETL budgets | [Dated resource audit](s1-resource-budget-20261231.md) | Live read-only evidence; CPU/RAM correction local, activation and storage quotas pending |
| S2 ML worker | [Controlled worker preparation](ml-worker-s2.md) | Approved digest/model required; private readonly releases, restricted metrics, separate activation/rollback; not deployed |
| Healthy traffic and metadata | [Traffic generator](traffic-generator.md) | node2; recurring traffic must be coordinated with experiments |
| CPU / RAM experiments | [CPU](cpu-pressure.md), [RAM](ram-pressure.md) | Approved lab only; preserve UTC phases, config hashes and cleanup evidence |
| Host CPU / RAM experiments | [Host pressure](host-cpu-ram-pressure.md) | Node2-only implementation; resource-bounded asynchronous execution and immutable M2 evidence; live acceptance pending |
| Application interruption / degradation | [Cause, controlled HTTP503 scenario and qualification gates](application-interruption.md) | Historical partial-window evidence preserved; opt-in async implementation, not deployed or scientifically qualified |
| Probe-only network degradation | [Network integration](network-degradation-integration.md) | Issue #21; pinned M3 controller/#109 guard, temporary label-preserving Blackbox routing and independent rollback; staging/pilot approval pending |
| Prometheus activation / restore | [Alerting runbook](prometheus-alerting.md) | Existing container and TSDB; use the M1 Ansible path, not the older M4 mount/restart path |
| Image scan / GHCR publication | [Continuous delivery](continuous-delivery.md) | Publication is separate from deployment and deployed N-1 state |
| Restricted metadata transfer | [M1 sync](m2-sync.md), [M2 protocol](../m2/ground_truth_automation.md) | Installation, one-shot transfer, import and timer activation are distinct gates |
| PostgreSQL / ETL installation | [M2 S1 deployment](../m2/deployment-s1.md), [ETL](../m2/etl.md) | M2 owns credentials, migrations, cursor/replay and DB restoration |
| M4 services | [M4 deployment](../../deploy/m4/README.md) | M4 owns API/Alertmanager/Grafana; its historical Prometheus integration section is superseded by the M1 runbook above |
| Data restoration | [M2 backup/restore](../m2/backup_restore.md), [retained validation](../m2/backup_restore_validation.md) | Reuse isolated restore evidence; no production failure is implied |

## Validation evidence and acceptance ledger

The [29 December evidence reconciliation](evidence-reconciliation-20261229.md)
adds a fixed 17-run healthy increment, retrospective host qualification limits
and the legacy node2 UUID disposition. It preserves the historical ledger below;
no run approval, import or dataset reassignment is implied.

| Scope | Verified or implemented | Still pending |
|---|---|---|
| Baseline / exporters / canonical rules | Merged inventory, Compose/Ansible and seven host plus five lab recordings; [RAM run](ram-pressure.md) has live scrape and resource evidence | Initial 19 December storage/Ansible screenshots mentioned in Issue #9 are not published here; no replacement cold boot was performed |
| Healthy feature coverage | [PR #84 report](healthy-run-scrape-coverage-20261227.md) and [161-row CSV](evidence/healthy-run-scrape-coverage-20261227.csv): 190,063 / 190,080 recording samples, **99.9911%**; source scrape checks reported separately | Coverage does not prove source-to-commit lag p95 ≤90 s or approve any run |
| Traffic maintenance / sync pilot | [Bounded pause, frozen inventory and restoration](traffic-maintenance.md) | Implemented for review; no live pause, synchronization activation or deployment |
| Legacy archival | [Authorized ad39 archival receipt](legacy-archival-20261230.md) | Completed30 December; original bytes/metadata preserved outside scans; no import or qualification |
| Scenario provenance | [PR #79 manifest](scenario-evidence/2026-12-27/manifest.json) and [checksum](scenario-evidence/2026-12-27/SHA256SUMS): 174 completed at its fixed snapshot, 151 imported / 22 pending / 1 validation-only | Historical missing configs/phases remain explicit; later inventory and container-failure evidence are in pending [PR #87](https://github.com/aliiios/aiops-pfs/pull/87), not silently added to that snapshot |
| M4 monitoring integration | Merged [PR #72](https://github.com/aliiios/aiops-pfs/pull/72); approved reload at 2026-12-28 01:15:20 UTC, 11 UP targets, three healthy alerts and unchanged container/TSDB; [retained result](https://github.com/aliiios/aiops-pfs/blob/b98fe75dc96b6084a6310082c625723c20a5eb3d/docs/m1/evidence/issue8-20261228/pr72-reused.json) is carried by pending PR #91 | Successful reload is not executed rollback, exporter recovery or complete notification acceptance |
| M2 synchronization | Merged [PR #77](https://github.com/aliiios/aiops-pfs/pull/77), single-lock sender and restricted SSH design, offline sender/worker and service-permission regressions | Accounts/keys/units/inbox, runtime permissions, one-shot checksums and M2 import/replay must be verified after separate installation approval; timers remain a separate decision |
| Network segmentation / quotas | Bindings in main; proposed access matrix and read-only evidence in [PR #86](https://github.com/aliiios/aiops-pfs/pull/86) | Observed lab→core SSH/exporter reachability violates full isolation; PostgreSQL/ETL resource budgets and denial tests remain open |
| ETL scrape / operational rules | M2 exporter merged; pending [PR #82](https://github.com/aliiios/aiops-pfs/pull/82) and [PR #88](https://github.com/aliiios/aiops-pfs/pull/88) own scrape activation and operational rules/mandatory fresh ETL gates | Review, integration and approved live activation; retain existing M4 rules; ingestion-lag distribution still missing |
| Release / recovery | Publication policy merged in [PR #73](https://github.com/aliiios/aiops-pfs/pull/73); live publication evidence and bounded deployment in pending [PR #89](https://github.com/aliiios/aiops-pfs/pull/89); recovery procedures/observations in pending [PR #91](https://github.com/aliiios/aiops-pfs/pull/91) | Approved digest deployment, deployed N-1 rollback, isolated failure/recovery and matched-workload overhead measurement |

The ledger records the observed status at the baseline, not a promise about
future main. Pending implementations and their live acceptance remain owned
by their existing PRs. This documentation PR copies neither their code nor
their evidence. [PR #83](https://github.com/aliiios/aiops-pfs/pull/83) owns the
bounded disk/M3 alignment; it is not an authorization to execute the scenario.

## Reference integrity and review

Local links/anchors and pinned pending-PR file references are checked against
Git objects. The scenario manifest checksum and coverage CSV hash are
verified without recollecting samples or querying PostgreSQL. For the existing
batch checksum, run from the repository root:

```sh
(cd docs/m1/scenario-evidence/2026-12-27 && sha256sum -c SHA256SUMS)
git diff --check
```

This documentation revision checked 94 local links (including nine anchors)
and two immutable GitHub file references with no missing targets. The batch
manifest contains 174 unique UUIDs and passes its retained SHA-256; the
coverage CSV contains 161 rows and matches its report's retained SHA-256.
Issue/PR references were checked against the GitHub inventory. These are
documentation/integrity checks, not new live acceptance measurements.

Issue #9's deliverables are present for review. Its acceptance also requires
human rereading and an explainable demo: [the demo route](individual-report.md#read-only-demo-route)
is prepared, but a spoken rehearsal and reviewer approval are not claimed.
The issue remains open; no reviewer is assigned by this change.
