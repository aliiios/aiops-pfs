# M1 individual contribution report and demo route

Role: infrastructure, monitoring, reproducible lab experiments and delivery.
Contributor: Elmahdi Ammari (M1). Status at main `34ef0fb`, 2027-01-01.
This is a technical contribution report with traceable deliverables, not a
claim that all project acceptance or peer review has finished.

## Contributions and ownership

| Contribution | Existing implementation / evidence | Result and limit |
|---|---|---|
| Three-host infrastructure and storage | [Installation route](installation.md), [inventory](../../infra/ansible/inventory.ini), [network ADR](adr-network.md) | Docker/Ansible roles, SSD guards, private bindings and bounded lab resources; initial screenshot publication and complete segmentation acceptance remain incomplete |
| Monitoring and shared metric contract | [#82](https://github.com/aliiios/aiops-pfs/pull/82), [#88](https://github.com/aliiios/aiops-pfs/pull/88) | ETL monitoring deployed. Latest verified inventory: 12 UP targets, 19 recording rules and three healthy M4 alerts. |
| Reproducible healthy and fault traffic | [Traffic](traffic-generator.md), [CPU](cpu-pressure.md), [RAM](ram-pressure.md), [174-run manifest](scenario-evidence/2026-12-27/manifest.json) | UUID/UTC/config hashes, workload snapshots, scheduling coordination and cleanup. CF6C validation-only and historical provenance gaps remain explicit |
| M4 alerting integration | [Merged PR #72](https://github.com/aliiios/aiops-pfs/pull/72), [runbook](prometheus-alerting.md) | Staged validation, checksum snapshots, controlled reload and recovery gates; successful approved live reload preserved container/TSDB. A real rollback was not executed |
| Restricted M2 metadata transport | [#77](https://github.com/aliiios/aiops-pfs/pull/77), [runbook](m2-sync.md) | One-shot transfer and transactional import validated: 701 checksums, 8 inserts, 224 unchanged; replay found all 232 unchanged. Recurring timers remain disabled. |
| CI and image delivery | [CI](../../.github/workflows/ci.yml), [publication guide](continuous-delivery.md), [release policy](../../deploy/cd/release.py) | Added infrastructure/data integration gates and trusted scan/digest promotion; publication is separate from live release deployment |
| Deployment and recovery automation | [#89](https://github.com/aliiios/aiops-pfs/pull/89), [#91](https://github.com/aliiios/aiops-pfs/pull/91), [#131](https://github.com/aliiios/aiops-pfs/pull/131) | Merged implementation for controlled deployment, rollback and recovery. Full live acceptance remains pending. |

M1 supplies collection, infrastructure and transport. M2 owns PostgreSQL,
ETL correctness, transactional run import, qualification and approvals. M3 owns
ML models and evaluation; M4 owns incidents, notifications, API and dashboards.
Integration work preserves their canonical rules, contracts and ownership.
No M2/M3/M4 component is credited here as an individual M1 implementation.

## Verified operational progress through January 1, 2027

- Healthy host observations: six qualified runs, two per host,
  providing 354 valid training-only windows. Three additional
  observations were executed by M3 under delegated coordination;
  M2 completed qualification.
- Network degradation: run `bd090ee1-f356-452a-96c3-3be24ca4cbac`
  completed successfully. Median latency was 3.635 ms in baseline,
  253.857 ms during fault and 3.703 ms after recovery.
  Evidence integrity and rollback were verified.
- Host CPU/RAM: corrected implementation merged in #133 after
  an interrupted CPU attempt. Replacement execution remains pending.
- Disk growth: reviewed implementation staged; the approved bounded
  payload cannot demonstrate an 80% saturation crossing.
- Application degradation: #115 and #131 merged; live experiment
  and recovery acceptance remain pending.
- ML deployment: #126 merged and trusted ML image publication
  verified after #134. Production activation remains conditional
  on scientific release approval.
- Resource enforcement: reviewed PostgreSQL and ETL CPU/RAM
  limits are not deployed. Compose drift and maintenance
  coordination remain unresolved.
- Network isolation: the custom ACL is not deployed. IPv6 remains
  enabled on all three nodes, requiring compatibility assessment.
- Recurring synchronization: #116 merged, but its updated
  maintenance service is not deployed and timers remain disabled.

Implementation, deployment, operational acceptance and scientific
qualification are tracked separately. Outstanding requirements
must not be presented as completed results.

## Engineering decisions and lessons

The [network ADR](adr-network.md) records why private bindings and local
bridges need explicit source/forwarding controls. The full lab isolation
criterion remains unsatisfied, even with healthy connectivity and bounded
containers. A narrow host sender must not silently authorize lab workloads.

The Prometheus runbook separates staged syntax/layout checks, a verified reload
and fresh scrapes. Named TSDB preservation and checksum-backed snapshots reduce
recovery ambiguity. The sender similarly separates a stable generation from
transfer success, M2 import success and ML approval; locking preparation and
transfer together prevents manual senders from replacing one another's batch.

Evidence must preserve units, denominators, UTC intervals and missingness.
The 99.9911% recording result is scoped to 9,504 healthy minutes; it is neither
universal exporter uptime nor a per-window ingestion-lag distribution. A known
configuration SHA-256 proves byte identity, not scientific qualification.
Published image N-1 is also distinct from a previously deployed N-1 release.

## Read-only demo route

This five-minute route is prepared for human rehearsal; no spoken rehearsal
or reviewer sign-off is claimed by the documentation PR.

1. **Topology and responsibility (1 min):** explain the [host diagram](architecture.md#three-host-topology),
   private service paths and the unresolved lab-denial exception.
2. **Collection and semantics (1 min):** follow [measurement/provenance flow](architecture.md#measurement-and-experiment-provenance)
   from 15-second samples to closed UTC 60-second windows. Explain NULL versus
   real zero and why recording coverage differs from ingestion lag.
3. **Evidence (1 min):** open the [coverage CSV](evidence/healthy-run-scrape-coverage-20261227.csv)
   and [batch manifest](scenario-evidence/2026-12-27/manifest.json). Trace one UUID
   to its hash and phase status; show CF6C exclusion and missing provenance.
4. **Operations (1 min):** explain the [controlled reload/restore](prometheus-alerting.md)
   and [single-lock sender](m2-sync.md). Use saved evidence; no restart, fault,
   transfer or timer activation is part of the demonstration.
5. **Limits and next decisions (1 min):** use the [acceptance ledger](README.md#validation-evidence-and-acceptance-ledger)
   to identify reviews, deployment approvals, lag evidence and isolation tests.

Optional live demonstration, only with existing authorized read access: inspect
Prometheus readiness, targets and rule health on node0. Timestamp observations;
if current inventory differs from the saved snapshot, explain the difference
rather than substituting it into historical evidence. Keep credentials and
sensitive environment output off screen. Issue #9 remains open until the
human review/demo acceptance is recorded.
