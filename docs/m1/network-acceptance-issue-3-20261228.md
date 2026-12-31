# M1 issue #3: network access matrix and acceptance audit

Status: **acceptance incomplete; matrix proposed for review**. This updates the
local audit of 2026-12-28 00:15 UTC with a second read-only snapshot at
00:21:24–00:21:29 UTC. No firewall, resource limit or service was changed.
This documentation PR does not close [issue #3](https://github.com/aliiios/aiops-pfs/issues/3).

Repository baseline: `0be7f5f5ab1671727e44864e370054b7ee2bd853`.
Configuration fingerprints and selected live evidence are retained in
[evidence/issue3-network-20261228](evidence/issue3-network-20261228/).
They describe collected state, not proof that every deployed file equals main.

## Scope and topology

Issue #3 asks for inventory, ports, connection tests and permissions, with
"aucune route lab vers le socle". S1/node0 is `10.10.1.1` (monitoring,
PostgreSQL, ETL, API and dashboards), S2/node1 is `10.10.1.2` (analysis), and
S3/node2 is `10.10.1.3` (experimental lab). All share a directly connected
`10.10.1.0/24` network. Separate Docker bridges alone do not remove this route.

Node0 has monitoring `172.18.0.0/16`, exporters `172.19.0.0/16`, and data
`172.20.0.0/16`. Node1 exporters use `172.18.0.0/16`. Node2 exporters use
`172.18.0.0/16` and lab `172.19.0.0/16`. These are local bridges, not routed
cross-node container address ranges. None reports `Internal=true`. ETL and
the M4 API, worker and Grafana join both node0 monitoring and data networks;
PostgreSQL joins data only and Alertmanager/blackbox join monitoring only.

## Access matrix for review

"Required" below means justified by existing architecture/configuration,
subject to owner review of this matrix; it is not evidence of an enforced
allowlist. Source restrictions apply to new connections; corresponding return
traffic must remain possible. TCP probes establish connection availability,
not SQL/TLS authentication, application health or payload authorization.

| Authorized source / scope | Destination | Port / protocol | Purpose and basis | Verification / decision |
|---|---|---|---|---|
| Trusted management workstation / Ansible controller | node0, node1, node2 management endpoint | 22/TCP, SSH | Administration; `infra/ansible/inventory.ini` | SSH available on all; source IP allowlist needs owner approval |
| node0 backup sender only | node1 restricted backup receiver | 22/TCP, SSH | Encrypted replication; `data/backup/push_backup_s2.sh` | node0→node1 TCP open; forced key/command not re-audited |
| Authorized offsite backup client | node1 restricted backup receiver | 22/TCP, SSH | Offsite retrieval; `data/backup/pull_backup_offsite.sh` | Required; external path/identity not tested here |
| node1 M3 service (`10.10.1.2/32`) | node0 `10.10.1.1` | 5432/TCP, PostgreSQL over TLS | M3 database access; M2 HBA/firewall templates | Open; HBA template restricts role `aiops_ml_svc`; live TLS/login not retested |
| ETL, M4 API/worker/Grafana on node0 data bridge | `postgres` on data bridge | 5432/TCP, PostgreSQL | Ingestion, incidents and dashboards; M2/M4 Compose | All four service namespace TCP paths open; retain distinct DB roles |
| node0 Prometheus | node0/node1/node2 private addresses | 9100/TCP, HTTP | node-exporter scrapes; `monitoring/prometheus/prometheus.yml` | All three open from Prometheus namespace; other source access is not required |
| node0 Prometheus | node0/node1/node2 private addresses | 8080/TCP, HTTP | cAdvisor scrapes; same config | All three open from Prometheus namespace; other source access is not required |
| node0 Prometheus and blackbox | node2 `10.10.1.3` | 8081/TCP, HTTP | Lab metrics and health probes; Prometheus config | Both namespace paths open |
| node2 k6 generator on lab bridge | `lab-api:8080` (or local private mapping `10.10.1.3:8081`) | 8080 or 8081/TCP, HTTP | Healthy/experimental traffic; traffic and S3 Compose | Running k6 shares lab bridge; no core destination required |
| node0 Prometheus | `blackbox` on monitoring bridge | 9115/TCP, HTTP | Probe exporter | Open; no host publication |
| node0 blackbox, ETL, incident worker, Grafana; Prometheus self-scrape | `prometheus` on monitoring bridge | 9090/TCP, HTTP | Health probe, extraction, incidents, dashboards, self-monitoring | Four external service namespace paths open; host UI loopback only |
| node0 Prometheus | `etl` on monitoring bridge | 9108/TCP, HTTP | ETL health/metrics; `data/compose.s1.yml` | Open; no host publication. Main Prometheus config has no ETL job, so connectivity does not prove collection |
| node0 Prometheus | `alertmanager` on monitoring bridge | 9093/TCP, HTTP | Alert delivery; Prometheus config | Open |
| node0 Prometheus and Alertmanager | `aiops-api` on monitoring bridge | 8000/TCP, HTTP | Metrics and authenticated notifications; Prometheus/Alertmanager configs | TCP open from both; credentials not read or exercised |
| Trusted local administrator, via SSH tunnel when remote | node0 `127.0.0.1` | 9090, 9093, 3000, 8000/TCP, HTTP | Prometheus, Alertmanager, Grafana, API UI; M1/M4 Compose | Live bindings loopback only; private-address probes refused from all three hosts |
| Local host resolver/client | local `127.0.0.53/54` | 53/UDP and TCP, DNS | Host DNS resolver | Loopback listeners observed; upstream resolver destinations not approved by this matrix |
| Host time/DHCP clients | Infrastructure time/DHCP servers | 123/UDP (NTP), 68→67/UDP (DHCP) | Host prerequisites | Server identities and egress rules remain pending; loopback 323/UDP is chrony control, not NTP serving |
| CloudLab control plane only, pending provider confirmation | Host management interfaces | 111/TCP+UDP; 16505/TCP; node0 16534/TCP+UDP | rpcbind, pubsub/control listeners observed in initial audit | Provider-owned source scope is unverified; no application authorization inferred from listener existence |
| node2 lab workloads | node0/node1 core endpoints | All new connections, except separately approved narrow exception | Required deny for lab isolation | **FAIL:** lab container reaches 22, 8080 and 9100 on both core nodes |
| Any source outside approved rows | Project services | All protocols/ports | Proposed default deny | Not currently enforced as a complete policy |

The proposed M1 metadata sender on PR #77 needs a separate, explicit exception
if adopted: a restricted **host** sender node2→node0 SSH/22, forced write-only
receiver and dedicated identity, never lab workload access. It is not on this
main baseline or authorized by this audit. Reconcile that exception with the
literal issue #3 criterion before enabling it.

## Existing controls and observed exposure

UFW is inactive on all nodes. This does **not** mean no firewall is present.
Live IPv4 INPUT, OUTPUT and FORWARD default policies are ACCEPT; Docker
installs forwarding and bridge rules. Node1/node2 DOCKER-USER contain no
extra restrictions. IPv6 rules were collected as well; IPv6/external path
reachability was not tested.

Node0 `aiops-m2-pg-firewall.service` is active and enabled. Its live raw
PREROUTING and DOCKER-USER rules require the private interface `enp6s0f0`
and source `10.10.1.2/32` for inbound connections to `10.10.1.1:5432`.
These match the checked-in firewall script. Reboot persistence was not tested.
The HBA source template additionally requires SCRAM/TLS for the M3 role and
rejects other remote sources; its local trust and Docker subnet entries are
not evidence of equivalent authentication for every client. Live HBA contents
and database role grants were not checked in this task.

All hosts expose SSH on wildcard IPv4/IPv6 addresses. rpcbind and CloudLab
control listeners also need a provider-aware authorization decision.
Exporter binding to a private IP prevents direct public-IP publication, but
does not restrict which private sources connect. Initial audit `ss` evidence
showed these listeners; selected JSON evidence retains the firewall and Docker
publication facts, excluding public management addresses and secrets.

## Connectivity evidence and limits

At 00:21 UTC, one bounded TCP connection attempt per destination was made
without application payload or authentication. Each host tested all three
private addresses on 22, 5432, 9090, 9093, 3000, 8000, 8080, 9100 and 8081:
81 observations. The existing lab API container tested node0/node1 on the
same list except 8081: 16 observations. Seven existing service network
namespaces supplied 21 additional required-flow observations using host
Python through `nsenter -t <container-pid> -n`. This checks network paths by
IP, not container DNS resolution or application credentials. No container
was created, restarted or attached to another network.

| Tested destination | node0 host | node1 host | node2 host | Lab API container |
|---|---|---|---|---|
| node0 PostgreSQL 5432 | Open locally | Open | Timeout | Timeout |
| node0 9090/9093/3000/8000 private IP | Refused | Refused | Refused | Refused |
| node0 SSH 22, exporters 8080/9100 | Open | Open | Open | **Open, isolation gap** |
| node1 SSH 22, exporters 8080/9100 | Open | Open | Open | **Open, isolation gap** |
| node2 API 8081, exporters 8080/9100, SSH 22 | Open | Open | Open | Not part of the core-denial probe |

All other sampled private endpoints refused connections except node2→node0
PostgreSQL, which timed out. `errno=111` means refusal; `errno=11` was returned
by the socket timeout path. A refusal on an unbound address does not prove a
filtering policy. TCP reachability to SSH does not imply successful login.
The k6 network namespace was not independently tested. No claim covers all
ports, upstream ACLs, external interfaces, UDP or IPv6.

## PostgreSQL and ETL quotas: M2 coordination request

Follow-up: M2 #118 supplied the numeric project budgets. The
[31 December resource audit](s1-resource-budget-20261231.md) verifies current
Docker/ancestor-cgroup limits, storage capacity and usage, and proposes local
CPU/RAM corrections. Live activation, swap/PIDs policy and enforceable storage
allocation remain pending. The following measurements retain their 28 December
historical scope.

Effective Docker inspection reports `Memory=0`, `NanoCpus=0`, `CpuQuota=0`
and no explicit PIDs limit for both PostgreSQL and ETL. `data/compose.s1.yml`
also declares no CPU/memory limits for either. Host-sized memory in stats is
not a reservation. One idle snapshot showed PostgreSQL about 45 MiB and ETL
about 27 MiB; these observations cannot size safe limits or peak requirements.

| Component | Required M2 decision before a limits PR | Evidence needed for validation |
|---|---|---|
| PostgreSQL | Explicit CPU cap, memory cap/headroom, swap policy and connection/process budget; account for shared_buffers, per-query work_mem, concurrency, ingestion, ML/API queries and backup overlap | Representative peak CPU/RSS, connections, query latency and backup load; preserve persistent volume and verify no OOM/recovery regression |
| ETL | Explicit CPU and memory cap with bounded extraction/upsert batches; process budget; capacity to finish a 60-second cycle without cursor backlog | Peak extraction/batch memory, cycle duration and retry behavior; lag p95 against 90 seconds, freshness/stale signals and replay correctness |
| Shared SSD | Decide storage/WAL/backup retention budget and reserve free space; container CPU/RAM caps do not limit persistent volume growth | Current data/WAL/backup sizes, growth/retention and free-space thresholds; no volume resize or deletion in this task |

M2 should supply numeric budgets based on those measurements, coordinate the
node0 aggregate budget with M1 and consumers, then propose compatible Compose
changes. No numeric limit is approved or installed here. Existing node2 limits
are independently confirmed: API 1 CPU/256 MiB; k6 0.5 CPU/256 MiB; cAdvisor
0.5 CPU/512 MiB; node-exporter 0.5 CPU/256 MiB. All four are unprivileged.

## Evidence, reproduction and remaining decisions

The evidence JSON retains command exit codes, exact iptables rules, live
network memberships, selected Docker limits, all TCP results and UTC bounds.
`source-config-sha256.json` fingerprints the thirteen relevant source files
at the baseline; `SHA256SUMS` covers all four evidence JSON files. Verify with:

```sh
cd docs/m1/evidence/issue3-network-20261228
sha256sum -c SHA256SUMS
```

Read-only firewall/listener reproduction on each node:

```sh
sudo ufw status verbose
sudo iptables -t raw -S
sudo iptables -S
sudo ip6tables -S
sudo ss -lntu
sudo systemctl show aiops-m2-pg-firewall.service -p ActiveState -p UnitFileState
```

Use `socket.socket().connect_ex((private_address, port))` with a one-second
timeout for the enumerated TCP paths; close the socket without sending data.
For service namespaces use the current container PID, never a retained PID.
Avoid dumping complete Docker inspections or environment variables: those can
contain credentials. The evidence includes only selected nonsecret fields.

Issue #3 remains open: M1 must review allowed source scopes, provider control
traffic and the host-sender exception; propose lab egress/ingress controls;
coordinate numeric quotas with M2; and rerun denial tests after a separately
authorized implementation. External/IPv6 controls, DB authentication and
reboot persistence remain unverified. This PR provides reviewable evidence
and a proposed matrix, not operational acceptance.

## Follow-up implementation

[Scoped lab segmentation tooling](network-segmentation.md) implements reusable
host and Docker-forwarding controls for the confirmed private IPv4 paths,
with offline tests and bounded rollback. Unresolved source scopes, IPv6,
sender-exception/persistence decisions and live acceptance remain explicit;
this follow-up does not alter the retained audit or approve resource quotas.
