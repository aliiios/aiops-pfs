# Issue #3: scoped host and Docker lab isolation

Baseline: merged PR #86, main `657b52c`. The [reviewed matrix and retained audit](network-acceptance-issue-3-20261228.md)
remain authoritative. This change implements its confirmed **private IPv4 lab-to-core denial**
in a separately owned nftables table. It does not turn unresolved management,
CloudLab, external backup, DNS/NTP/DHCP or IPv6 requirements into guessed allowlists.
No firewall was applied, service restarted or server configuration changed for this PR.

## Policy and preservation of existing paths

`infra/ansible/network-acl.yml` defaults to plan; `files/network_acl.py` renders
and optionally applies an atomic `inet aiops_m1` table. Hooks at priority -10
cover host INPUT/OUTPUT and FORWARD after DNAT but before Docker filter rules.
Existing iptables/nftables tables, policies and M2 raw PostgreSQL restrictions
are never flushed, replaced or bypassed by an unconditional global accept.

| Flow | Scoped behavior |
|---|---|
| node2 host → node0/node1 private addresses | Deny all protocols, including existing lab-initiated connections; separately approved exception allows only aiops-sync UID → node0 TCP/22 |
| node2 forwarded/container traffic → core private addresses | Deny before source NAT on every ingress interface; changing Docker bridge cannot borrow the host sender exception |
| core host INPUT from node2 | Deny; node0 may allow TCP/22 only with explicit exception approval and verified root-controlled restricted receiver key policy |
| core Docker DNAT from node2 | Deny using conntrack original private destination, so published container IP/port rewriting cannot bypass the restriction |
| Replies to core-initiated traffic | Preserve established/related **reply direction**, including monitoring/health and administration; no blanket established exemption for lab-initiated sessions |
| Prometheus → exporters/lab; M3 → PostgreSQL; node0 → node1 backup; approved external administration/offsite backup | Outside this narrow denial or reply direction; existing filtering still applies |
| S1 Docker M2/M4 PostgreSQL, ETL, API, Alertmanager, blackbox | Internal paths unchanged; independent M2 raw/HBA policy remains authoritative |

The host sender exception is off by default, because #86 requires reconciling
it with the literal lab-denial criterion. An existing sender unit or receiver
account without approved exception blocks preflight rather than silently
breaking synchronization. This configuration supplies network constraints,
not SSH authentication: stage and validate PR #77 separately. Root on node2
can bypass UID/namespace controls; untrusted privileged lab containers remain
outside the threat model and must not be admitted.

The core SSH exception relies on node2's pre-SNAT source guard: core sees a
SNATed container as the host. Apply/verify node2 first, then each core host.
Never leave that exception enabled without the source guard, including through
reboot, Docker changes or recovery. This PR deliberately does **not** install
boot persistence or change Docker's service dependencies. Coordinated fail-closed
boot ordering/persistence and reboot validation are therefore blockers to
unattended production activation of the exception. Transient test deployment
requires a staffed window and rollback of the core exception before removing
the node2 guard. A default-deny firewall for all hosts is not claimed.

## Preflight and transaction safeguards

Preflight requires exact hostname/private address, mounted SSD, existing
Docker DOCKER-USER chain and active M2 PostgreSQL firewall on node0. It inspects
node2's actual lab bridge and dedicated non-login sender UID, never hardcodes
container IP allocations. It refuses any non-loopback interface where IPv6 is
not disabled: no dual-stack acceptance is inferred from an IPv4 policy.
Confirm IPv6 requirements with owners; this code does not disable IPv6 itself.
A reviewed dual-stack extension is required if IPv6 remains active.

Plan performs nft `--check` only; it installs no rules. Ansible check mode skips
remote execution and cannot prove runtime behavior. Approved apply targets one
host, requires explicit scope approval and verified source guard for core hosts,
and never confirms itself. A root-only state directory, exclusive lock, ownership
checks, SHA-256 intent and observed table content prevent adoption of unmanaged
tables or blessing drift. Confirmed identical applies return UNCHANGED.

Pending state is published through a unique mode-0600 temporary file in the
same directory: serialize, flush, fsync the file, atomic replacement, then fsync
the parent directory. Both the initial rollback snapshot and post-activation
update use this path. A killed writer can leave an ignored private temporary
file, but cannot truncate the recovery pointer. Before the first durable state
publication, no rollback timer is armed and no rules are changed. Once armed,
the independent service can read either complete version; both retain the same
previous configuration and token. Confirmation renames and rollback removal
also sync the state directory. This does not extend the transient timer to
survive systemd/host failure or change the documented boot-persistence limits.

Before mutation the helper saves the previous **owned table only**, checks nft
syntax and arms a systemd rollback timer for 120 seconds. nft replaces the table
atomically. Any caught failure attempts restoration; an unconfirmed transaction
rolls back independently of the SSH/Ansible connection. Failed recovery retains
`pending.json` for investigation. Power/daemon loss or a stopped systemd manager
cannot be covered by that transient timer. No volume, global ruleset or M2 rule
is removed. Operators must preserve state and the rollback helper until recovery.

## Proposed procedure, after separate approval only

Do not execute these commands for this PR. Use a reviewed merged checkout,
trusted console fallback and a staffed maintenance window. Refresh interfaces,
IPv6, source addresses, ACLs, active incidents and scheduled experiments first.

```sh
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/network-acl.yml --syntax-check
# Future read-only plan; an installed sender/receiver requires an approved exception.
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/network-acl.yml --limit node2
# Future approved bounded apply, node2 first:
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/network-acl.yml --limit node2 \
  -e network_acl_action=apply -e network_acl_execute=true -e network_acl_scope_approved=true
```

Only after the sender exception is explicitly agreed, add
`-e network_acl_sync_exception_approved=true` consistently on both endpoints.
After node2 verification, plan/apply node0 and node1 separately, adding
`-e network_acl_source_guard_verified=true` for core applies. Do not infer this
flag from a previous deployment; inspect the currently installed source guard.
Do not proceed if boot ordering, unknown addresses, active IPv6 or the host
exception is unresolved.

Within each 120-second window, use fresh management SSH and bounded non-disruptive
checks from the reviewed matrix: Prometheus target health/fresh scrapes, M3 TLS
DB access, M2 restricted SSH, backup paths and M4 connectivity. Negative checks
must originate in the lab container namespace and fail to reach core SSH,
exporters and PostgreSQL; test host UID separation as well. Testing only an
existing management session or an already-established scrape is insufficient.
M2 owns authenticated DB validation; do not run an import or send backup/run data
merely to test connectivity without approval.

### ML-to-PostgreSQL TLS acceptance (coordinated with M2/M3)

Within each 120-second verification window, open a **new** connection from the
actual M3 runtime on node1 to node0's private endpoint. Reuse the provisioned
CA and mode-0600 passfile described in the [M2 deployment guide](../m2/deployment-s1.md).
For the host client, as `rssp` on node1, the following read-only command requires
certificate/hostname validation and never prompts for or prints a password:

```sh
PGOPTIONS='-c statement_timeout=5000' psql -X -w -v ON_ERROR_STOP=1 \
  'host=10.10.1.1 port=5432 dbname=aiops user=aiops_ml_svc connect_timeout=5 sslmode=verify-full sslrootcert=/home/rssp/.config/aiops/ml-db/ca.crt passfile=/home/rssp/.config/aiops/ml-db/pgpass' \
  -c 'BEGIN READ ONLY; SELECT current_user, current_database(), inet_client_addr(), inet_server_addr(), ssl, version, cipher FROM pg_stat_ssl WHERE pid = pg_backend_pid(); COMMIT;'
```

Require exactly one SSL row with `ssl=true`, a negotiated TLS version/cipher,
`current_user=aiops_ml_svc`, database `aiops`, client source `10.10.1.2` and
a server address matching M2’s verified PostgreSQL container endpoint. DNAT
may expose a `172.20.*` server address in SQL even though the client connects
to `10.10.1.1`; do not mistake that for a connection to the wrong host. Treat
missing rows, failed certificate verification, wrong
identity/source or timeout as failed acceptance: leave the rollback deadline
armed. A host-client success alone does not prove an ML-container path; repeat
from the existing ML runtime using its already mounted CA/passfile paths,
without creating a client container or changing mounts for this check. Retain
UTC/nonsecret results before and after ACL activation and after rollback if
triggered. Coordinate a bounded representative **read** with M3 if needed;
no SQL write, schema change, import or service restart is part of this gate.
Do not weaken `verify-full`, add credentials to connection strings or dump
environment variables to get a passing result. This procedure is prepared,
not live TLS evidence collected by this PR.

Only after all checks pass, use the printed transaction token on that host:

```sh
sudo python3 -IB /usr/local/lib/aiops_network_acl.py confirm --token TOKEN
# Explicit restoration, or recovery of a retained pending transaction:
sudo python3 -IB /usr/local/lib/aiops_network_acl.py rollback --token TOKEN
```

Confirmation keeps the independent rollback timer armed while `pending.json`
is atomically promoted to `accepted.json` and the parent directory is fsynced.
Only then is the timer stopped. A failed rename leaves the pending recovery
pointer and timer intact. If interrupted after the accepted rename but before
directory sync or timer shutdown, the timer/retry acquires the same lock,
re-syncs the accepted directory and treats that token as confirmed: it makes
no nft changes. The durable pending record's full snapshot/token is retained
through promotion. Persistent storage failure still requires operator recovery;
no host-power-loss or failing-filesystem guarantee is added.

Rollback of an already confirmed token is intentionally a no-op, including a
stale timer firing while a newer generation is pending. It cannot undo an
accepted policy or consume the newer transaction's state. Explicit `rollback`
above is for **unconfirmed** pending recovery; a confirmed policy reversal
requires a separately reviewed new change/transaction, not replay of its old
rollback token.

Expired pending confirmation, a wrong token or changed table is rejected;
repeating confirmation for the already accepted token is idempotent. Failure to
confirm leaves the deadline active. Inspect `/var/lib/aiops-network-acl/pending.json`
from a trusted session after a recovery error. Stop rollout and investigate;
never flush global chains, disable M2 protection or delete state to bypass guards.

## Offline validation and remaining acceptance

Automated tests cover source guard versus host UID, replies versus original
connections, DNAT matching, unknown policy rejection, arm-before-mutation,
rollback on failure, drift, deadline/token rejection and confirmed idempotency.
CI additionally runs six nft `--check` variants in fresh network namespaces;
it never installs firewall rules. Run:

```sh
python3 -B -m unittest discover -s tests/infra -p test_network_acl.py -v
sudo env PYTHONPATH="$PWD" python3 -B tests/infra/check_network_acl_syntax.py
```

Local namespace Netlink access is restricted in this development environment;
kernel-backed syntax validation is delegated to CI. Unit tests and Ansible
syntax checks run locally. No live positive/negative connectivity or reboot
acceptance is claimed.

Remaining blockers: explicit host-sender exception approval; management/provider
and external source scopes; all confirmed core addresses (the current guard
covers only the matrix's two private IPv4 addresses, not unknown public paths);
IPv6 policy/disabled-state verification; production boot persistence/order;
and approved live denial/allowed-flow/rollback/reboot tests. Full Issue #3
acceptance remains incomplete. M2 #118 now supplies PostgreSQL/ETL CPU, memory
and storage budgets; the
[31 December resource audit](s1-resource-budget-20261231.md) proposes the
CPU/RAM correction. Activation, swap/process policy and enforceable storage
allocation remain pending.
