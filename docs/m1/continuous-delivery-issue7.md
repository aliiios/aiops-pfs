# Issue #7: publication, controlled deployment and N-1 recovery

Baseline: `0be7f5f5ab1671727e44864e370054b7ee2bd853`. This extends the
existing [CD2/CD3 workflow](continuous-delivery.md), without rebuilding or
republishing its successful releases. No deployment, production reload or
live rollback was performed. Issue #7 remains open for review and live proof.

The publication pipeline is now consolidated in the [CI → scan → publish
workflow](continuous-delivery.md). The historical release evidence below remains
unchanged and retains its original workflow/run identities. The controlled
Ansible deployment, smoke gates, volume preservation and deployed N-1 state
implemented in PR #89 remain the controlled path. The explicit application
degradation opt-in below extends its transaction; no automatic server deployment
is added.

## Verified publication evidence

Two successful trusted **Lab image release** runs retain valid release.json
artifacts. Exact upstream CI run/attempt identities were checked with the
existing `release.check_ci` policy. Both scan and publish jobs succeeded,
including the real Trivy CRITICAL gate. Direct authenticated read-only GHCR
requests verified that version tag, full commit tag and digest reference all
return identical manifest hashes. The config blob hash and OCI revision
label match the release commit. Anonymous pull-scoped registry tokens were
kept in process memory and are absent from evidence and logs.

| Publication | Commit | Version | Manifest digest |
|---|---|---|---|
| [Latest successful release](https://github.com/aliiios/aiops-pfs/actions/runs/52192623619) | `0be7f5f5ab1671727e44864e370054b7ee2bd853` | `v0.52192623619.1` | `sha256:fe4887db016353b3621754baddd674c29b6180280f441b3996bd20a3017c13fb` |
| [Previous successful release](https://github.com/aliiios/aiops-pfs/actions/runs/52190442256) | `cf91aae8dd8d3d50486cd3201ea97ad6b4bb7969` | `v0.52190442256.1` | `sha256:708275074be661576f566bc40b2a518acd2aef0a7d4b589fd4d8c3d3d091d056` |

Repository: `ghcr.io/aliiios/aiops-lab-api`. Full immutable image references,
upstream CI identifiers, config digests and step conclusions are retained in
[evidence/issue7-20261228](evidence/issue7-20261228/). Published N/N-1 and
deployed N/N-1 are different inventories: deployment rollback uses the
previous successfully deployed release, not simply the previous registry tag.

## Implemented controls

`infra/ansible/release-lab.yml` stages the approved manifest, existing release
policy/schema and new `deploy/cd/deploy_lab.py` in a private temporary
directory. It targets `lab:&node2` only. The helper refuses other hosts,
missing SSD mounts, pending scenario recovery and conflicting k6 experiment
containers. The shared nonblocking scenario lock spans preflight, pull,
traffic coordination, activation, smoke and recovery; symlink locks are
rejected. This protects against CPU/RAM/container-failure runners using the
same lock. Existing recurring traffic is stopped and resumed only if it was
active before the transaction. Inactive traffic remains inactive.

The helper accepts only the existing exact release schema and approved GHCR
digest references. It verifies local RepoDigests, linux/amd64 and revision
labels after pull, before stopping traffic. It preserves the base Compose
file, validates its service count, CPU/memory limits and private port binding,
and rejects planned mount changes against the actual container. Anonymous
or unsupported mount specifications require separate review. It scopes
`docker compose up` to `lab-api`, with `--no-build --pull never --no-deps`.
It never runs Compose down, deletes volumes, prunes images, or touches the
PostgreSQL/ETL/API/ML services. A named-volume or bind-mount identity change
after recreation fails verification and triggers restoration.

Smoke checks retry within fixed bounds: `/health` must return 200/`Healthy`,
`/` must return 200/`AIOps Lab Application`, and `/metrics` must expose finite,
nonnegative request/error counters. The running local image ID must match
inspection of the requested immutable reference. All subprocess calls have
timeouts and failures expose generic messages rather than daemon/auth output.

## Persistent state and failure behavior

Root-owned mode-0700 `/var/lib/aiops-lab-release` retains mode-0600 atomic
records and a tiny `active.json` Compose image override. `state.json` holds
current and previous image/release descriptors, degradation opt-in/control hashes,
mount identities and the
base Compose checksum. Do not edit these records or discard N/N-1 cached
images. A changed base Compose file requires a separate infrastructure review.

The first apply captures the existing immutable local image ID as a
**bootstrap fallback**. That local `:dev` image has no release provenance and
must not be described as a verified GHCR N-1. After two distinct successful
approved release applies, `previous` identifies a verified deployed release.
Reapplying the current digest with the same opt-in/control hash runs verification
without recreating the container or rotating previous state. A same-digest
opt-in change is a real transaction with a retained N-1 configuration.
Rollback consumes the retained previous
slot; a later roll-forward must use an approved release manifest.

Before mutation, `pending.json` saves the prior state and traffic intent. A
smoke, image or mount verification failure restores the previous cached image
and verifies it before resuming traffic. If restoration fails, pending remains
and future applies are blocked. Rerun the playbook with `release_action=rollback`
to recover an interrupted transaction, including when the new application is
stopped/missing. SIGTERM/SIGINT during activation attempt the same restoration.
SIGKILL, power loss and daemon failure require explicit pending recovery;
there is no claim of automatic recovery from an uncatchable termination.

The producer stays stopped through the durable `state.json` commit and read-back
validation. Only then may the saved traffic intent resume it. This applies to
same-digest opt-in changes as well as image changes. Before every recreation,
including automatic rollback and explicit interrupted-transaction recovery,
the helper stops and verifies the producer independently of its saved intent.
Verification requires the known traffic unit to be inactive/failed with no main
PID or remaining cgroup, and no running `aiops-k6-*` container. An unknown unit
state, failed inspection or surviving container blocks recreation; untracked
containers are not stopped to make admission pass.

Recovery validates the restored image/opt-in/mounts and durably restores the
saved deployment state before resuming traffic. Restoring bootstrap state also
fsyncs state-file removal. A late state-write acknowledgement failure or partial
producer-start failure rechecks quiescence before rollback. If stop, restore,
smoke or state confirmation cannot be established, pending remains and traffic
is left paused wherever its stop was confirmed. No rollback recreation is
allowed while the producer is observed running.

The old `infra/ansible/deploy-lab.yml` is the historical source-build bootstrap
path. It is not the release/rollback path and must not be run during managed
release operations. Future control-plane deployment must use the shared lock;
an unrelated administrator command can bypass application-level locks.

## Proposed operator procedure after separate approval

Use only a retained release.json downloaded from the trusted successful
Actions run. Schema validation alone does not authenticate an arbitrary file.
Before requesting execution, review the exact run, manifest checksum and
digest, preserve local rollback images, confirm no active/queued experiments,
and coordinate a lab maintenance window with data collection owners. Keep
registry credentials in existing protected Docker configuration; never put
credentials in inventory, extra variables, manifests or Git. Public package
pulls need no new personal token.

```sh
python3 deploy/cd/release.py validate /approved/release.json
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/release-lab.yml \
  --limit node2 -e release_manifest=/approved/release.json
```

For a separately authorized N-1 rollback or pending recovery:

```sh
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/release-lab.yml \
  --limit node2 -e release_action=rollback
```

Check mode stages no deployment transaction and cannot prove runtime behavior.
No command above was executed against node2 for this PR. After each approved
operation, retain UTC observations of running image, release/version, smoke
results, volume names/mounts and recurring traffic recovery. Record the exact
N→N+1→N sequence; a mock rollback is not live acceptance evidence.

## Explicit HTTP503 capability opt-in — separate deployment approval

For the reviewed [application degradation scenario](application-interruption.md),
an approved image containing `lab/app/fault.py` can be deployed with
`release_allow_degradation=true`. The default is false. The controlled helper
atomically sets `AIOPS_ALLOW_DEGRADATION` to exactly `1` or `0` in its private
image/configuration override. It preserves the base Compose, resource limits,
port, mounts and service scope; it accepts no arbitrary extra Compose file.
`infra/compose.app-degradation.yml` remains the standalone contract fixture.

The playbook hashes the reviewed checkout's `lab/app/fault.py` and passes that
fingerprint with the explicit opt-in. Before traffic changes, the helper checks
the existing release digest/platform/revision and runs a short, nonroot,
read-only, network-isolated status check of that cached image, with no host
mounts, bounded CPU/memory/PIDs and a ten-second in-container deadline. The
image and running application must use UID65534, the control bytes must match,
and the gate must report enabled, inactive and no
retained state. This check never arms or clears a fault. The running application
is then checked for the same opt-in and control hash plus an idle gate and the
existing HTTP/counter smoke contract. Unknown/active/retained gate state or an
image missing the reviewed control fails closed.

After the current experiment completes and recovery, locks and a maintenance
window are verified, a separately approved operator may run:

```sh
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/release-lab.yml \
  --limit node2 -e release_manifest=/approved/release.json \
  -e release_allow_degradation=true
```

Enabling capability does not execute a scenario. Keep the reviewed asynchronous
scenario launch and scientific qualification as separate approvals. The release
manifest schema/publication pipeline is unchanged; the approved digest must
contain the exact control source from the reviewed deployment checkout.

Pending state durably records both image and opt-in/control hash before traffic
is stopped. Failure, explicit N-1 rollback and interrupted-transaction recovery
restore that recorded pair and verify it before traffic resumes. Use the same
`release_action=rollback` command above without a new opt-in: retained state is
authoritative. An older image-only descriptor means disabled and remains valid
even without `fault.py`; restored Compose explicitly supplies `0`. A previously
enabled N-1 retains its own control fingerprint without depending on the current
checkout's version. Invalid opt-in/hash inputs and opt-in arguments on rollback
are rejected. SIGKILL/power loss still require the documented explicit pending
recovery; no new automatic crash-recovery guarantee is claimed.
Once opt-in state is recorded, use the corrected helper for all subsequent
release/recovery operations; an older image-only helper cannot restore that setting.

This integration was implemented and tested offline. No deployment, gate arm,
traffic interruption or remote check was performed; the running CPU observation
is unaffected.

## Validation and remaining live acceptance

The original Issue #7 validation covered32 offline CD tests for publication policy,
immutable identity, N-1 selection, idempotence, smoke failure, failed recovery,
pending recovery, mount preservation, resource/port drift, overlapping locks,
stopped traffic and unsafe references. Infrastructure/lab regressions, Ruff
lint/format checks, Ansible syntax and node2-only host listing also pass.
CI runs all CD tests and checks formatting/lint of the new transaction code.

The explicit opt-in extension and M2 ordering correction pass59 offline CD tests, including same-digest
configuration changes, default-disabled application, capability rejection before
traffic mutation, control/gate inspection, exact failed-activation restoration,
enabled and legacy-disabled N-1, interrupted recovery, nonroot identity and
mount/lock protection.
The fake backend rejects every recreation while its producer is active. New
ordering assertions cover same-digest failures before replacement and after
durable write, successful commit-before-resume, interrupted recovery with an
unexpectedly active producer, partial start acknowledgement failure and failed
saved-state confirmation. They check exact restored state and retain pending
without resumption when recovery is uncertain. The synchronized branch includes
main `30b663d`; no live service operation is used by these tests.
All193 infrastructure regressions (two local root-only skips) and167 local lab
regressions pass. Eight controller-only Ansible cases verify typed arguments,
source hashing and rejection of ambiguous opt-ins/rollback overrides; actual
enabled/disabled Compose normalization, playbook syntax and Ruff/format pass.
These are offline checks, without node2 access or changes to the running CPU run.

Read-only node2 snapshot at **2026-12-28 00:54:51.973796 UTC** confirms the
application still uses `aiops-lab-api:dev`, local image ID
`sha256:8dfab663c73e14b54854f80b47f92f1a0e4dc7f51ca1aa36b1efa9ce960e5237`.
It is running with 1 CPU/256 MiB, private port 8081 and no application mounts.
No managed release state or pending container-failure recovery exists.
Consequently, live GHCR deployment and N-1 rollback remain **unmeasured**.
The existing lab Dockerfile uses a nonroot numeric user and its production
release was covered by the verified scan; no Dockerfile rebuild was repeated.

Remaining acceptance: reviewed PR, separately approved first deployment,
second distinct release and N-1 rollback, retained volume comparisons,
endpoint/metric and traffic-recovery evidence, and interrupted recovery
validation in an authorized lab window. This workflow covers the existing
lab-api release scope; it does not expand ownership into M2/M3/M4 releases.
Verify retained evidence with `sha256sum -c SHA256SUMS` in its directory.
