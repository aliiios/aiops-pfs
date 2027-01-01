# Issue #21: controlled Blackbox-path integration

Implementation for [Issue #21](https://github.com/aliiios/aiops-pfs/issues/21).
The original implementation used read-only network/configuration checks.
The separately authorized 1 January pilot and its read-only failure investigation
are recorded below; the correction described here has not been deployed.

## Dependencies and verified endpoint

Reuse **unchanged** M3 [merged PR #108](https://github.com/aliiios/aiops-pfs/pull/108),
commit `5f0f13a7cc4a879b6a4d2caaf7ef098b748d3801`: `proxy.py` and `control.py`.
Its contract is [M3's runbook](https://github.com/aliiios/aiops-pfs/blob/5f0f13a7cc4a879b6a4d2caaf7ef098b748d3801/docs/m3/network-degradation.md).
M1 implements orchestration, not a second proxy, gate or Unix-socket protocol.
Admission reuses the guard from [PR #109](https://github.com/aliiios/aiops-pfs/pull/109),
including merged [PR #127](https://github.com/aliiios/aiops-pfs/pull/127)'s
timer inspection correction, pinned to `b58302b42f0d8353f19fac8af3f252137b26a4ad`
(SHA-256 `0308370532eca0d362a3ef15ffd4b8d7e732d1aa17c0e94de942be1d86842e9f`).
Both dependencies are merged; the dependency correction is based on main `1c160d7`.
Deploying this correction still requires review/merge and explicit approval.
Source paths may point to separately reviewed
checkouts; stage and launch verify exact SHA-256 fingerprints from
`infra/ansible/vars/network-degradation.yml`. There is no remote Git fetch or
implicit checkout of a moving branch. Changed dependency contents need new review
and pins. A merged checkout can use the default source directories if bytes match.

[Passive source evidence](evidence/network-source-20261229.json) verifies
**10.10.1.1**, not the Docker address, at node2. Blackbox is `172.18.0.3` on
`aiops-s1_default`; Docker MASQUERADE translates its existing SYN on node0's
bridge to `10.10.1.1` at node2. The matched source port **44890** and TCP sequence
**3504070512** identify the same packet (2026-12-29 21:59:13.943569 UTC).
No HTTP payload or generated traffic was used. Reverify after network/container
changes; do not widen the allowlist if the source differs.

The controller binds only **10.10.1.3:18081**, permits source **10.10.1.1** and
`GET /health`, and forwards to **10.10.1.3:8081/health**. A separate owned nft
INPUT table drops other sources only for that destination/port. No OUTPUT,
FORWARD, NAT or existing ACL table is changed. The IP restriction identifies
node0, not individual processes on node0. The Unix socket has no network listener.

## What is preserved and how rollback works

The original static Blackbox target, `instance=http://10.10.1.3:8081/health`,
`target_id=s3.lab-api`, host/service/kind/env labels and canonical recording rules
remain unchanged. One relabel step **after** instance assignment changes only
`__param_target` for this target to the proxy. Prometheus continues to collect all
12 targets, 19 recordings and three M4 alert rules. `aiops:latency_ms` still comes
from `probe_duration_seconds`; no synthetic latency series, fabricated labels or
changes to application traffic are introduced. Normal k6 traffic stays running.

The existing Prometheus deployment library stages and validates all four rule
files, checks the directory bind/container/TSDB, reloads the existing container,
and verifies fresh successful scrapes including ETL. M1 retains a checksummed
private snapshot of the actual baseline. Drift against the reviewed baseline,
an existing deployment transaction, current alerts or unhealthy monitoring blocks
activation. A shared scenario flock and the existing Prometheus deployment lock
are held across routing and restoration, preventing competing deployments.

On node2, a root supervisor holds the shared scenario flock. The unchanged M3
controller runs as locked `aiops-network`, with no supplementary groups or
capabilities, CPU 10%, 128 MiB, 24 tasks, a hard runtime limit, read-only code and
private 0700 state; its Unix socket/journal are 0600. Requests run under that same
UID with Python environment/user-site loading disabled. The root orchestrator
uses the documented start/arm/status/stop interface, never reimplements it.

Independent recovery timers are armed **before** any proxy/ACL/routing mutation.
Root supervisors also have runtime limits and ExecStopPost recovery. The scoped
ACL intent and the checksum-verified routing ticket are durably published before
activation. Recovery kills only the exact UUID-owned supervisor if necessary,
restores the original target with fresh-scrape verification, stops the controller,
checks the proxy listener is absent and removes only the owned unchanged ACL.
Unrelated drift refuses destructive replacement and retains the snapshot/ticket.
A failed recovery is a blocker, never successful completion. Repeated cleanup
preserves already published evidence; timers become harmless no-ops after durable
completion. No boot-time service enablement or automatic server deployment exists.
Cold-host/power loss and changes by an administrator bypassing locks still require
reconciliation; the checks do not establish absence of all external actions.

## Profiles, startup barriers and future operations

| Profile | Baseline | Fault | Recovery | Delay |
|---|---:|---:|---:|---:|
| `pilot` | 60 s | 60 s | 60 s | 250 ms |
| `scientific` | 600 s | 600 s | 600 s | 250 ms |

Node2 first admits a zero-delay controller. Ansible waits only for admission and
node0's validated routing barrier, then releases phases; it does not wait for the
experiment. A missing, stale or failed barrier aborts and invokes rollback.
Global admission probes inspect all three nodes using the same pinned corrected guard;
node0/node2 continue checking known conflicts, storage/boot identity and monitoring.
Cross-host maintenance remains subject to the real coordination window.

The proxy stays at zero delay for a further 180 seconds after the phase recovery,
allowing node0 to restore the direct path and verify fresh scrapes first. These
post-phase samples are not the scientific recovery phase. Typical wall time is
about 6–7 minutes for the pilot and 33–34 minutes for the scientific profile,
including startup/cleanup. Independent lab recovery is bounded at 13/40 minutes,
respectively; the controller session never exceeds M3's 2400-second maximum.

Prerequisites before any launch:

- Merge/review dependencies and this integration; authorize staging separately.
- Reverify Blackbox source, unused proxy port, mount/free-space reserves, code
  checksums, healthy M4/ETL/Prometheus and no drift/pending recovery.
- Obtain M1/M2/M3 maintenance-free coordination and M4 notification readiness.
  The existing guard **still blocks legacy UUID `ad39e3fc...`**. Its approved
  disposition must be resolved without altering original bytes; no exemption,
  archival, completion synthesis or import is performed by these playbooks.
- No active/uncertain fault, competing host observation, restoration or scheduled
  conflict in the window. Never stop healthy services to make admission pass.
- Inspect the pilot's actual canonical latency change, availability, phase
  transitions and recovery before approving the scientific profile/repetitions.
  Scientific eligibility, partitions and approvals remain M2/M3 decisions.

Commands below are **prepared, not executed**. Run from the reviewed integration
checkout, replacing the coordination reference with an actually approved window.
The merged checkout contains both pinned dependencies, so source overrides are
unnecessary when its bytes match. Alternate reviewed source paths remain supported
and must pass the same fingerprint checks.

```bash
ansible-playbook -i infra/ansible/inventory.ini \
  infra/ansible/deploy-network-degradation.yml --limit node0,node2 \
  -e network_stage=true

ansible-playbook -i infra/ansible/inventory.ini \
  infra/ansible/launch-network-degradation.yml --limit node0,node2 \
  -e network_launch=true -e network_window_confirmed=true \
  -e network_source_reverified=true -e network_profile=pilot \
  -e "network_coordination_ref=${NETWORK_COORDINATION_REF:?Set approved window reference}"
```

A later separately approved scientific run uses `network_profile=scientific` and
a fresh UUID. No repetitions or dataset partitions are assigned automatically.
The playbook prints the common UUID; to inspect later without launching anything:

```bash
ssh node0 'sudo journalctl -u "aiops-network-experiment-UUID-*" --utc --no-pager'
ssh node2 'sudo journalctl -u "aiops-network-experiment-UUID-*" --utc --no-pager'
```

For explicit recovery of a known failed UUID, after checking retained state:

```bash
ansible node0 -i infra/ansible/inventory.ini --become -m command \
  -a '/usr/bin/python3 -IB /usr/local/share/aiops-network/network_integration.py recover-core --run-id UUID'
ansible node2 -i infra/ansible/inventory.ini --become -m command \
  -a '/usr/bin/python3 -IB /usr/local/share/aiops-network/network_integration.py recover-lab --run-id UUID'
```

## Immutable evidence and M2 handoff

Each node retains root-private `/srv/aiops/data/network-runs/UUID` evidence,
separate from the #77 automatic sender/import inbox. Configuration includes UUID,
profile, exact phase durations, source/controller/guard/producer fingerprints,
coordination reference, boot/storage and normal-service identities. Node2 records
UTC phase boundaries and the unchanged M3 fsynced controller journal (authoritative
fault arm/expiry observations). Node0 captures the exact canonical range-vector
queries and original recording sample timestamps, target state and restoration.
Raw recording samples are not one-minute feature windows; transitions, scientific
recovery and post-cleanup intervals require explicit M2/M3 exclusion/assessment.

No producer exposes an M2 `run.finished.ndjson` before both nodes have verified
cleanup. Each publishes an immutable role-final receipt after outcome checks.
Fetch requires both receipts and a freshly reserved private controller UUID path:

```bash
ansible-playbook -i infra/ansible/inventory.ini \
  infra/ansible/fetch-network-degradation.yml --limit node0,node2 \
  -e network_run_id=UUID -e network_handoff_dir=/tmp/network-handoff
(cd /tmp/network-handoff/UUID && sha256sum -c SHA256SUMS)
```

The single locked local publisher verifies source hashes, matching launch specs,
controller fault acknowledgement, phase sequence and direct-probe recovery. It
prepares the terminal bytes privately, validates them with M2's real parser in a
hidden validation view, then durably writes `SHA256SUMS` with every public artifact
including the digest of the prospective `run.finished.ndjson`. The checksum file
cannot hash itself. All source/derived files and the manifest are checked and
fsynced; the source directories are fsynced too. Only then is the staged terminal
atomically renamed into place, followed by the final directory fsync. There are
no subsequent evidence writes. Before that rename M2's consumer sees no complete
run; a failed preparation is not an importable failed/completed placeholder.

Retry after a pre-publication interruption validates the original role evidence
and regenerates any missing preparation. Matching bytes are reused without
changing their timestamps. After publication, retry validates all checksums,
repeats the durability flush and returns the same result without changing evidence;
this also handles interruption immediately after rename but before directory fsync.
An already visible bundle with missing/corrupt checksums fails inspection and is
never silently rewritten. No source/historical metadata is repaired or altered.

Failed experiment outcomes stay aborted/unqualified. Pre-admission failures
without an actual observation start stay operational audit evidence and are not
synthesized into experiment runs. Missing/uncertain recovery never becomes
approved data. A partial fetch is preserved: retry fetch into a fresh parent;
publication retry within an already fetched intact source bundle is safe. No
PostgreSQL write, approval, labeling, partition change or transfer to M2 occurs.
Preserve J10 chronological boundaries, held-out runs and embargo during review.

## Validation scope

### Pilot guard incident — 1 January 2027 UTC

Pilot `22d8f0d3-bbea-4fb3-99b8-623e7290cbf0` completed all three 60-second
phases, but the node2 guard rejected its post-phase hold. Its immutable lab
receipt remains `success=false`; this run is not a passed pilot. Both roles'
declared file hashes verify. Direct routing was restored by 14:10:16 UTC,
the proxy/controller and scoped ACL were removed, both locks were free and
all 12 targets, 19 recordings and three M4 alert rules were healthy. Median
canonical latency was 3.632/253.894/3.476 ms (four samples per phase);
availability remained 1. These observations do not qualify data or assign splits.

The integration still deployed the pre-#127 guard (`155fdbd2...`). The UTC-bounded
node2 journal records ordinary `sysstat-collect.service` starting and finishing
successfully at 14:10:01, immediately before the rejection. An offline replay
of a waiting→running transition for its verified timer/trigger produces
`inspection_uncertain` with those deployed bytes, and no finding with #127's
bytes. This confirms an obsolete dependency and a reproducible inspection defect.
The historical rejection discarded its finding, so its exact unit/reason cannot
be established retrospectively; sysstat is correlated evidence, not proof of the
specific triggering exception. No genuine fault or maintenance conflict has been
established by this evidence. The current pinned probe is clear, which does not
prove what happened at the historical rejection.

This correction pins stage and launch to #127 without copying or relaxing the
guard. It also records the exact findings and horizon as an `admission_blocked`
timeline event before cleanup hashes the evidence, and includes findings in the
exception/journal. Preparation rejects without creating a run; diagnostics never
change an existing terminal bundle. A diagnostic-write failure still rejects.
Process arguments and unit descriptions are not included. Active/uncertain
faults, maintenance, legacy evidence, locks and independent rollback remain guarded.

[Checksummed investigation evidence](evidence/network-pilot-guard-20270101/evidence.json)
and its [manifest](evidence/network-pilot-guard-20270101/SHA256SUMS) preserve the
observations and uncertainty. No correction was staged and no retry or full run
was launched. After review/merge and separately approved staging, use the existing
stage/launch commands above from the corrected checkout (without the old guard
source override), with fresh source, monitoring and maintenance checks. Retry a
new `pilot` UUID first; the full profile remains blocked until that pilot passes.

Offline validation of this correction: 168 infrastructure tests (one local
service-context skip), 249 M2 data tests (10 opt-in database skips), and all 167
lab tests pass. The network tests include the actual configured guard source,
real M2 consumer validation and immutable completion replay. All three network
playbooks pass Ansible syntax checks; the evidence manifest verifies. Local
HTTP/Unix test fixtures require socket permission; their sandbox-denied first
attempt passed when rerun with that permission. No remote test or DB integration
was used. CI results are separate from these local checks.

### Earlier validation

Review correction on main `053bec6` (30 December): 33 network integration/handoff
tests pass, including the real M2 consumer, a SIGKILL before final rename, checksum
and fsync failures, interrupted final directory fsync and immutable replay. The
full M1 infrastructure suite runs 160 tests (one environment skip), the offline
M2 suite runs 241 (10 opt-in database skips), and all 93 M1/M3 lab tests pass.
All three network Ansible playbooks pass syntax checks. Data validation CI also
runs the handoff tests with M2's installed dependencies, without connecting to a
database. Deployment, pilot execution and per-run qualification remain pending.

At merged-main base `192b618`, 24 M1 orchestration/handoff regressions pass; the
infrastructure suite runs 135 tests with two environment-dependent skips, all 70
existing lab tests pass, and all 23 pinned M3 tests pass. Three Ansible syntax
checks and local launch-spec rendering pass. All six existing ACL variants plus
the proxy policy pass `nft --check` in empty namespaces without applying rules.
The temporary route passes promtool via stdin against all four read-only live rule
files (19 recordings, three alerts), with no installation or reload.

Regression tests cover endpoint/profile limits, one-step routing and label
preservation, controller reuse/UID, deadman ordering, interrupted ACL commit,
failed/repeated restore, immutable completion across a crash, two-node source
hashes and M2 parsing. CI validates the candidate's complete Prometheus layout and
checks the scoped nft policy in an empty namespace using `--check` only.
M3's pinned local proxy/controller tests are run separately without changing its
implementation. Full-duration CloudLab behavior, cross-node failure/host-loss
recovery, ACL positive/negative access and scientific signal remain live acceptance
work after approval. Local tests and read-only source verification are not a live
experiment qualification.
