# M1 installation and operational handoff

Start with the [documentation index](README.md) and [architecture](architecture.md).
This guide orders existing assets; component runbooks retain their detailed
commands. Baseline: main `d11600d`, 2026-12-28. It describes a new installation
and the handoff of existing hosts, not an instruction to redeploy CloudLab.

## Prerequisites and inventory

Use a reviewed merged-main checkout and record its full commit. The controller
needs Git, SSH, Ansible and the configured management aliases `node0`, `node1`,
`node2`. [Inventory](../../infra/ansible/inventory.ini) uses `rssp`, Python 3
and private service addresses; management DNS/SSH keys remain outside Git.
Each host needs trusted administration, Python 3, Docker Engine/Compose and
the persistent SSD mounted at `/srv/aiops`. Packages, SSD partitioning and
formatting are prerequisites, not automated by the M1 baseline playbook.

| Host / role | Private IP | Deployment ownership |
|---|---|---|
| S1 / node0, stable core | 10.10.1.1 | M1 monitoring; M2 PostgreSQL/ETL; M4 API, incidents and dashboards |
| S2 / node1, analysis | 10.10.1.2 | M3 ML; M1 exporters; M2 backup replica coordination |
| S3 / node2, lab | 10.10.1.3 | M1 lab application/traffic; bounded scenarios coordinated with M2/M3 |

Read-only checks before any approved operation:

```sh
ssh node0 'hostname -s; mountpoint /srv/aiops; docker compose version'
ssh node1 'hostname -s; mountpoint /srv/aiops; docker compose version'
ssh node2 'hostname -s; mountpoint /srv/aiops; docker compose version'
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/baseline.yml --syntax-check
```

Confirm private interfaces/routes and Docker subnet non-overlap using the
[network ADR](adr-network.md) and [M2 network checks](../m2/deployment-s1.md#deterministic-docker-data-network).
On an existing deployment also record container/image identities, volumes,
free storage, active incidents, scheduled traffic/experiments and drift.
Stop on conflicting ownership, unmanaged data or missing rollback evidence.
Keep secrets and full environment/config dumps out of evidence and Git.

## Initial setup order, only after approval

| Order | Existing implementation | Gate and handoff |
|---|---|---|
| 1. Dedicated Docker storage | [docker-storage.yml](../../infra/ansible/docker-storage.yml) | Fresh hosts only: requires an existing SSD mount and no containers or volumes. Reconfigures Docker/containerd storage and restarts daemons; never use as an in-place migration |
| 2. Host baseline | [baseline.yml](../../infra/ansible/baseline.yml) | Checks mount, starts/enables Docker, creates project/data directories; does not provision firewall isolation |
| 3. Host metrics | [deploy-node-exporter.yml](../../infra/ansible/deploy-node-exporter.yml) | Deploys node-exporter and cAdvisor, binds private addresses, checks metrics; inspect effective resource caps |
| 4. Lab bootstrap | [deploy-lab.yml](../../infra/ansible/deploy-lab.yml) | Builds the lab API on node2 and verifies health; historical bootstrap, not managed digest deployment or N-1 rollback |
| 5. Monitoring foundation | [deploy-prometheus.yml](../../infra/ansible/deploy-prometheus.yml), [M1 runbook](prometheus-alerting.md) | Cached images, full staged validation, existing TSDB preservation; initial S1 network allows M2/M4 to attach. Bootstrap warnings about unavailable M4 services require later verification |
| 6. Data and incidents | [M2 S1 guide](../m2/deployment-s1.md), [M4 service guide](../../deploy/m4/README.md) | Owners stage secrets, DB roles and their services; verify dependencies before final monitoring acceptance. Use M1's controlled reload for Prometheus, not M4's older mount/restart integration |
| 7. Healthy collection | [deploy-traffic.yml](../../infra/ansible/deploy-traffic.yml), [traffic runbook](traffic-generator.md) | Traffic deployment starts recurring load: approve scheduling first and avoid overlap with experiments |
| 8. Scenario assets | [deploy-scenarios.yml](../../infra/ansible/deploy-scenarios.yml), [CPU](cpu-pressure.md), [RAM](ram-pressure.md) | Asset installation and fault execution are separate approvals; require shared lock, limits, cleanup and normal-traffic recovery |
| 9. Metadata transport | [deploy-m2-sync.yml](../../infra/ansible/deploy-m2-sync.yml), [sync runbook](m2-sync.md) | Stages only; verify identity/forced key, reader/runtime permissions, complete marker and hashes, then M2 import/replay before scheduling |

A source-build bootstrap must not overwrite a managed release. The merged
[release guide](continuous-delivery.md) covers publication; pending
[PR #89](https://github.com/aliiios/aiops-pfs/pull/89) owns controlled digest
activation and N-1 recovery. Use it only after review/merge and execution approval.
Likewise, do not substitute pending scrape/rule/recovery branches for main.

## Acceptance before handoff

Use [the acceptance ledger](README.md#validation-evidence-and-acceptance-ledger)
for dates and evidence, and record what was actually installed:

- Match host, image, mount and quota identities to the approved version. Protect
  PostgreSQL and TSDB volumes; never remove them to make a validation pass.
- Validate the complete Prometheus rule set for that revision. Main at this
  baseline has host/lab/incident files: 12 recordings, three M4 alerts and 11
  targets after M4 is ready. PR #82/#88 would change this inventory; do not
  carry baseline counts forward without updating verification.
- Require fresh scrapes and rule health, not readiness alone. Recording-rule
  sample coverage, exporter scrape availability and ETL ingestion lag are
  separate measurements. Reuse the [healthy-period evidence](healthy-run-scrape-coverage-20261227.md).
- For synchronization, separate transport success from transactional import
  success and run approval. Keep both timers disabled until joint acceptance.
- Retain commit, UTC times, nonsecret command results, denominator/units,
  configuration SHA-256 and exact rollback snapshot. Link existing evidence
  rather than copying snapshots into a new report.

For a failed monitoring update use the automatic recovery and exact
`prometheus_restore` procedure in the [rollback runbook](prometheus-alerting.md#rollback).
Exporter restart, cold boot and network-fault exercises need their own approved
window; the proposed isolated procedures remain in
[PR #91](https://github.com/aliiios/aiops-pfs/pull/91).
