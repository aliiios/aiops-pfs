# ADR M1-001: private service paths and explicit lab boundaries

Date: 2026-12-28. Baseline: merged main `d11600d`.
Status: topology and binding decisions are implemented; complete lab-denial
policy and the host-sender exception require coordination and acceptance.
Related: [Issue #3](https://github.com/aliiios/aiops-pfs/issues/3),
[architecture](architecture.md), [installation](installation.md).
This ADR records the existing design and unresolved decisions; it applies no rules.

## Context and decision

Keep the three physical roles: stable core S1/node0 `10.10.1.1`, analysis
S2/node1 `10.10.1.2`, lab S3/node2 `10.10.1.3`, as defined by
[inventory](../../infra/ansible/inventory.ini). Their private addresses share
`10.10.1.0/24`; placing containers on separate bridges does not remove that route.

Publish host exporters on the private IP and Prometheus/M4 administration on
loopback. Use authenticated management SSH and tunnels for operator access.
Blackbox, ETL metrics and service-to-service monitoring use Docker DNS on
S1 rather than additional public host ports. See
[exporters](../../infra/compose.exporters.yml), [monitoring](../../infra/compose.s1.yml)
and [M4 service bindings](../../deploy/m4/compose.yml).

Use M2's deterministic data bridge `172.20.0.0/16`; coordinate any subnet
change with its [HBA policy](../../data/deploy/s1/pg_hba.conf), M4 attachments
and [network deployment procedure](../m2/deployment-s1.md#deterministic-docker-data-network).
Other Docker CIDRs are deployment observations, not portable service addresses.
The published PostgreSQL path is private `10.10.1.1:5432`; remote M3 uses
source `10.10.1.2/32`, TLS and its dedicated role. Host filtering and database
authentication are complementary controls, owned jointly with M2.

Keep experimental traffic inside node2's lab network with bounded application
and k6 resources. Restrict faults to approved lab resources. Host resource
limits contain allocation but do not implement network isolation.
[Traffic](../../infra/compose.traffic.yml) and [lab Compose](../../infra/compose.s3.yml)
are the executable configuration, not a new platform or orchestration layer.

The merged [M1 synchronization design](m2-sync.md) introduces a narrow
**host-originated** node2→node0 SSH path using aiops-sync, source restriction,
forced write-only rrsync, pinned trust and a dedicated inbox. This does not
justify access from arbitrary lab containers. Reconcile that exception with
Issue #3's literal "aucune route lab vers le socle" before activation; no
unqualified claim of zero lab-to-core routes is made.

## Tradeoffs and rejected shortcuts

Private bindings reduce public exposure while preserving remote scrapes;
loopback UIs add an SSH-tunnel step for administrators. A private address is
not a source allowlist. Docker bridges provide service discovery and local
separation, but require explicit host/forwarding controls for cross-host denial.
Do not treat an absent listener or TCP refusal as proof of a firewall policy.

Do not expose admin UIs broadly, share unrestricted SSH credentials for metadata
transfer, flush Docker-managed firewall chains, or recreate active data networks
to resolve drift. Coordinate changes with CloudLab management/control traffic,
return paths, backups, M2 and M4. The existing Level 1 Docker/Ansible architecture
is sufficient; no Kubernetes or additional networking platform is introduced.

## Evidence and unresolved acceptance

The proposed access matrix, listeners, IPv4/IPv6 policy snapshots and bounded
TCP tests live in [PR #86](https://github.com/aliiios/aiops-pfs/pull/86), with
[the pinned audit](https://github.com/aliiios/aiops-pfs/blob/323767d7945fff0dfef18929f41b24f0f2347f84/docs/m1/network-acceptance-issue-3-20261228.md).
It records active M2 PostgreSQL filtering but also lab-container reachability
to SSH/exporters on both core hosts. These observations prevent full isolation
acceptance. The complete matrix is maintained there rather than duplicated here.

Remaining decisions: authorized management/provider source scopes, lab egress
and ingress denial, the restricted host-sender exception, IPv6/external paths,
firewall persistence and numeric PostgreSQL/ETL CPU/RAM/process/storage budgets.
Require approved changes followed by positive required-flow tests and negative
lab-denial tests. Do not infer TLS login, payload authorization, hard disk quotas
or reboot safety from TCP connectivity or Compose memory settings.
