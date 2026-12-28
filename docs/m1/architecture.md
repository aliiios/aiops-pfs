# M1 architecture and evidence flow

Baseline: main `d11600d`, 2026-12-28. Diagrams describe configured roles and
flows; arrows do not prove enforced ACLs or current service health. Dashed
arrows are pending activation. See the [network ADR](adr-network.md) and
[acceptance ledger](README.md#validation-evidence-and-acceptance-ledger).

## Three-host topology

```mermaid
flowchart LR
  Admin[Trusted management / Ansible] -->|SSH 22| S1
  Admin -->|SSH 22| S2
  Admin -->|SSH 22| S3
  subgraph S1["S1 node0 - 10.10.1.1 - stable core"]
    P[Prometheus and blackbox]
    E[ETL - M2]
    DB[(PostgreSQL - M2)]
    AM[Alertmanager - M4]
    API[API / incident worker / Grafana - M4]
    X1[Host exporters]
    P -->|scrape| X1
    E -->|query 9090| P
    E -->|SQL| DB
    API -->|SQL| DB
    API -->|query / probes| P
    P -->|scrape /metrics 8000| API
    P -->|alerts 9093| AM
    AM -->|authenticated webhook 8000| API
    P -.->|ETL scrape 9108 - PR 82| E
  end
  subgraph S2["S2 node1 - 10.10.1.2 - analysis"]
    ML[ML worker - M3]
    X2[Host exporters]
  end
  subgraph S3["S3 node2 - 10.10.1.3 - lab"]
    K[k6 / bounded scenarios]
    APP[Lab API - 8081 private publication]
    X3[Host exporters]
    K -->|lab bridge HTTP 8080| APP
  end
  P -->|private 9100 / 8080| X2
  P -->|private 9100 / 8080| X3
  P -->|metrics / blackbox 8081| APP
  ML -->|TLS SQL 5432| DB
```

S1 monitoring network is `aiops-s1_default`; ETL also joins M2's
`aiops-m2-s1_data_network` (explicit `172.20.0.0/16`). M4 consumers use the
appropriate shared networks. The lab API/k6 share `aiops-s3_default` on node2.
These are host-local Docker networks, not cross-host isolation boundaries.
Prometheus and M4 admin endpoints publish on loopback and use SSH tunnels.
Sources: [inventory](../../infra/ansible/inventory.ini),
[M1 Compose](../../infra/compose.s1.yml), [exporters](../../infra/compose.exporters.yml),
[lab](../../infra/compose.s3.yml), [M2 Compose](../../data/compose.s1.yml) and
[M4 Compose](../../deploy/m4/compose.yml).

## Measurement and experiment provenance

```mermaid
flowchart LR
  Raw[Host / container / HTTP exporters] -->|15-second observations| Rules[Prometheus v1 recordings]
  Rules -->|closed UTC 60-second windows| ETL[M2 transactional ETL]
  ETL --> Features[(Features / checkpoints)]
  Run[UUID run: startup / finish / config / phases] -->|configuration SHA-256| Evidence[Immutable evidence references]
  Run -.->|PR 77: approved one-shot then scheduling| Inbox[Restricted node0 inbox]
  Inbox -.->|PR 75 worker: staged separately| Import[M2 stable-generation import]
  Import --> Runs[(Runs / provenance)]
  Features --> Qualify[M2 qualification / approvals]
  Runs --> Qualify
  Qualify --> Consumer[M3 versioned datasets]
```

The transport allowlist excludes k6 logs; those remain source evidence linked
by checksum in the [scenario manifest](scenario-evidence/2026-12-27/manifest.json).
Validation-only CF6C stays outside the importable inventory under `.audit`.
Missing metrics retain NULL/partial/missing semantics; missing provenance is
not reconstructed. A successful experiment or transfer never grants ML approval.
See the [v1 metric contract](../../contracts/metric.yml),
[dataset guide](../m2/datasets.md) and [synchronization runbook](m2-sync.md).
