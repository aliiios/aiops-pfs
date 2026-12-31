# S2 ML worker deployment preparation

**Prepared for review; no worker, ACL, credentials or Prometheus change has been
deployed.** This implements the M1 boundary around M3's existing worker and
[promoted release procedure](../m3/operator-runbook.md). It does not promote a
candidate, train models, approve scientific results or change PostgreSQL grants.

## Contract and security boundary

- Node1/S2 only; existing UID/GID **10001:10001** from `ml/Dockerfile`.
- Persistent private releases: `/srv/aiops/ml/releases/VERSION`. Each complete
  M3-promoted bundle is immutable, checksum-verified, root-owned/group10001,
  directory0750/files0440, mounted **read-only** at `/models`. The parent is0710.
  All models, manifests, selection/validation/test/approval evidence and the
  registry are retained. No automatic deletion or rewriting of old releases.
- Worker command is `--model-registry /models/registry.json --delay-s 30
  --replay-minutes 5 --metrics-host 10.10.1.2 --metrics-port 9108`.
  No provisional/empty registry fallback is used. The real M3 loader checks
  both profiles, model hashes, provenance, protected paths and package versions.
- `AIOPS_ML_DSN` fixes `aiops_ml_svc@10.10.1.1:5432/aiops`, `sslmode=verify-full`,
  `/run/credentials/ca.crt` and `/run/credentials/pgpass`; it embeds no password.
  [M2's native credentials](../m2/deployment-s1.md) remain unchanged. Root copies
  them once to `/srv/aiops/ml/credentials`; CA root-owned0444, pgpass
  **10001:10001/0400**, both read-only file mounts. Existing credentials are
  validated rather than silently rotated. Passfile wildcards/other roles fail.
- PostgreSQL permissions remain M2's existing restricted role: read approved
  feature/watermark inputs and perform the worker's existing idempotent writes.
  No superuser, migrations, grants or connection-string password is introduced.
  Activation performs the ordinary M3 worker's SQL operations; preparation never
  connects to PostgreSQL. SQL permission/TLS acceptance still belongs to M2/M3.
- Metrics are operational series at **10.10.1.2:9108/metrics**. There is no ML
  `/health` API. The optional S1 job scrapes every15s with a5s timeout. It adds no
  scientific target or canonical feature label. The base Prometheus config and
  all four rule files remain unchanged unless a separately approved candidate
  is explicitly selected.

## Approval and image distribution

`deploy/ml-worker/deployment.example.json` deliberately fails approval. Prepare
an operator manifest **outside Git**, containing:

- schema_version1, status `approved_for_deployment`, an immutable safe release_id,
  actual approved_by and evidence_ref for M1/M3/M4 authorization;
- an approved `ghcr.io/aliiios/REPOSITORY@sha256:...` image, its reviewed40-hex
  source_commit and the public M2 CA SHA-256;
- explicitly approved registry_sha256 and a complete files_sha256 map over every
  file in the M3-promoted release directory. The map includes registry.json,
  approval.json, selection.json, validation.json, test.json, both profile model
  artifacts and their manifests. No omitted/extra files or symlinks are accepted.

M3's scientific approval must already be `approved_for_release` and match the
registry's evidence fingerprints. This manifest **records** real approvals; it
must never be generated as if approvals occurred. Pin the exact manifest's SHA
for Ansible. Staging retains it privately under
`/var/lib/aiops-ml-deployment/approvals/VERSION.json`; an existing version cannot
be repointed to different bytes, an image or a different approval.

The image must come from the project's trusted-main build/scan publication
process with operator review of source commit, CI/security results and digest.
The existing lab publication workflow does not automatically publish an ML
image. **An approved ML publication is an activation prerequisite.** Do not
substitute a local tag or build on node1. CI builds/tests the ML Dockerfile but
never publishes or activates this worker from a PR.

A reviewed publisher builds the existing `ml/Dockerfile` with its required
explicit `UV_VERSION`, the committed `uv.lock`, and OCI labels
`org.opencontainers.image.source=https://github.com/aliiios/aiops-pfs` and
`org.opencontainers.image.revision=APPROVED_COMMIT`. Models, credentials and
local environments are excluded from the Docker context. Use existing protected
registry authentication (`docker login --password-stdin`), never tokens in CLI
arguments, files in Git, or disabled registry TLS.

Activation pulls only the approved digest, verifies RepoDigests, labels, user
and entrypoint, then runs the **real M3 registry loader inside that image** with
network disabled, no credentials, read-only root/models and the proposed limits.
The image/model source commits and approved baseline/forecast configuration
fingerprints must match, and the actual M3 runtime engine is constructed. This
checks trusted model/package/config compatibility before service replacement.
Model deserialization is execution of trusted artifacts; SHA-256 alone is not
an approval. No approved digest/model bundle was supplied or invented here.

## Resource assessment

The proposed **2 CPU cores and2 GiB RAM** are inference ceilings, not a measured
reservation or training budget. Compose uses `cpus: 2.0`, `mem_limit: 2g` =
2,147,483,648 bytes, `memswap_limit: 2g` (no additional swap),128 PIDs, threadpool
limits2, and a64MiB non-executable tmpfs. Docker logging uses the local driver,
10MiB ×3 files. Non-root/read-only/cap-drop-all/no-new-privileges apply.

These are conservative deployment proposals requiring M3 acceptance with the
actual approved bundle. No node1 benchmark or load was run during the ongoing
experimental campaign. The isolated loader check enforces the same limits;
Activation also verifies Docker isolation/mount settings and actual cgroup-v2 CPU,
memory, swap and PID caps; unsupported or unbounded limits fail acceptance. Further
post-activation acceptance must measure peak working set/RSS, CFS throttling,
PIDs/OOM counters, per-tick latency/backlog and freshness across representative
workloads. Compare aggregate S2 caps and free RAM/SSD before approval, including
training jobs and backup receivers. Increase limits only through reviewed input
changes; do not hide an OOM with automatic retries or label missing data healthy.

## Prepare files — separately approved maintenance-free window

From a reviewed checkout, with the real operator paths and approval reference:

```bash
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/prepare-ml-worker.yml \
  --private-key ~/.ssh/project1 \
  --ssh-common-args='-o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o UpdateHostKeys=no' \
  -e ml_stage_approved=true -e ml_window_confirmed=true \
  -e ml_coordination_ref=REPLACE_APPROVED_WINDOW \
  -e ml_release_manifest=/private/operator/deployment.json \
  -e ml_release_manifest_sha256=REPLACE_PINNED_MANIFEST_SHA \
  -e ml_model_source=/private/operator/promoted-release \
  -e ml_ca_source=/home/rssp/.config/aiops/ml-db/ca.crt \
  -e ml_pgpass_source=/home/rssp/.config/aiops/ml-db/pgpass
```

Sources for models/manifest are controller paths; credential sources are existing
node1 paths. Preparation checks global conflicts and unfinished host observations
on all nodes. It refuses an active worker/pending deployment, unsafe paths or
installed configuration drift. First preparation copies root-private helper,
Compose and nft policy, inactive systemd unit files and immutable models; it
starts/enables/reloads nothing. Existing configuration is never overwritten.
Configuration upgrades need a separate reviewed inactive-service procedure;
model/image upgrades reuse the installed immutable configuration. Check mode is
not proof of installation or activation; use syntax checks for offline review.

## Activate — explicit image/model/window and source-IP approval

Only after healthy observations/experiments and their recovery/locks are clear,
verify the actual source IP seen by node1 for requests from the Prometheus
container. The policy expects **10.10.1.1** after Docker NAT. Preserve the passive
packet/source evidence; do not infer it from the container's bridge IP.

```bash
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/release-ml-worker.yml \
  --private-key ~/.ssh/project1 \
  --ssh-common-args='-o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o UpdateHostKeys=no' \
  -e ml_activation_approved=true -e ml_window_confirmed=true \
  -e ml_metrics_source_verified=true -e ml_coordination_ref=REPLACE_APPROVED_WINDOW \
  -e ml_release_manifest=/private/operator/deployment.json \
  -e ml_release_manifest_sha256=REPLACE_PINNED_MANIFEST_SHA
```

Ansible refreshes global guards and rejects unfinished observations. The helper
holds a deployment lock and the shared node1 scenario lock; it rejects other
native/container workers and unknown managed containers. There is one Compose
project/service and no parallel worker during upgrades. Before any service
change, it durably writes pending state and arms a300s independent recovery
timer (bounded480s service). The activation command has a240s timeout with a15s forced-kill bound;
independent recovery is armed before service changes, so loss of Ansible or
termination releases the lock for the300s deadman. The90s freshness check also
bounds readiness. A fresh committed window ≤120s old, at least one successful tick
and zero failed ticks are required; a reachable metrics socket alone is insufficient.

A private two-field active.env contains only image and model-directory references.
On success, previous/current manifests and a unique confirmation token are fsynced
before pending removal/timer disarm. On failure, N-1 cached image/models/config
are restored and checked. First activation failure stops/disables the worker
without deleting models. Failed recovery retains pending evidence for the operator.
Recovery under the same lock is a no-op for an already confirmed transaction,
including interruption after confirmation but before pending removal.

`aiops-ml-worker.service` owns bounded restarts; Docker restart is `no` so a
host/Docker boot cannot expose a worker before its ACL. The worker **Requires**
the scoped ACL and boot recovery units. On reboot an unconfirmed transaction
restores previous references before worker startup; first-install failure has
no usable environment and cannot start. The ACL atomically changes only its own
`inet aiops_ml_metrics` table. It permits loopback health checks, restricts private
9108 to S1, and touches no SSH, PostgreSQL, backup or unrelated Docker traffic.
Failure loading the ACL prevents worker start. The restriction remains installed
when a unit is stopped; decommission requires separately approved scoped removal.

## S1 scrape candidate — separate approved activation

Render a new complete candidate locally; existing jobs and rule paths are retained:

```bash
python3 infra/ansible/files/render_ml_scrape.py \
  --base monitoring/prometheus/prometheus.yml --job monitoring/ml-worker/scrape.yml \
  --output /tmp/prometheus-with-ml.yml
# Validate with promtool and all four deployed rule files before approval.
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/deploy-prometheus.yml \
  -e prometheus_config_source=/tmp/prometheus-with-ml.yml \
  -e prometheus_config_source_approved=true
```

The second command is a **future separately approved live operation**, after S1
can reach fresh ML metrics and unauthorized node2 access is denied. It reuses
existing controlled Prometheus snapshot/validation/reload/restore, preserving M4
and ETL. No base configuration is changed by rendering. Verify the added job's
15s successful fresh scrapes, existing12 targets and19 recordings/three M4 alerts;
then expected targets become13. Review live drift before using the repository
base; never overwrite unrelated live changes merely to add one job.

## Rollback, restart and retained evidence

```bash
# Approved N-1 rollback, same role/CA/volume; no re-import or model retraining:
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/release-ml-worker.yml \
  -e ml_action=rollback -e ml_activation_approved=true -e ml_window_confirmed=true \
  -e ml_coordination_ref=REPLACE_APPROVED_WINDOW
# Explicit recovery after a failed/interrupted transaction:
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/release-ml-worker.yml \
  -e ml_action=recover -e ml_activation_approved=true -e ml_window_confirmed=true \
  -e ml_coordination_ref=REPLACE_APPROVED_RECOVERY_WINDOW
```

Rollback uses retained approved manifests and cached digest images; it requires
no registry pull and retains every model version. Never prune the current/N-1
images or model directories. Prometheus rollback remains the existing
`prometheus_restore=SNAPSHOT_ID` procedure and is separately coordinated.

An approved routine restart uses `systemctl restart aiops-ml-worker.service`
after the same conflict/observation checks, then verifies metrics and the single
worker. Do not run another native worker, Compose background instance or replay
CLI in parallel. Do not restart Docker to deploy this service. Logs are available
with `journalctl -u aiops-ml-worker --utc --no-pager` and the bounded Docker local
logs; never print pgpass or registry credentials.

Retain private approvals, pending/current/previous/confirmation/recovery JSON,
model checksums, worker image IDs, activation UTC, cgroup limits, S1 scrape and
negative ACL tests, TLS/role acceptance and M4 consumer observations. These are
operational release receipts, not scientific approvals or dataset partitions.
Live verification and approved publication/model inputs remain pending.

## Offline validation and pending acceptance

On base main `74bdbf54`, the infrastructure suite passes183 tests (four expected
local skips), and the ML suite passes439 tests (seven existing skips), including
M3's real model-registry loader/runtime-engine compatibility fixture. Ansible
syntax passes for preparation, release and existing Prometheus deployment;
Compose normalization, systemd unit verification and promtool3.17.0 configuration
validation (all four rule files) and canonical PromQL fixtures pass.

The unprivileged local environment cannot exercise UID switching or kernel
nftables namespaces. CI runs the permission smoke as root and checks the scoped
policy in an isolated network namespace, without applying host rules. CI also
builds the existing ML image and runs its non-root help smoke without networking.
These checks do not constitute a live S2 deployment, SQL/TLS acceptance, source-IP
verification, model approval or a resource benchmark. Those remain explicit gates.
