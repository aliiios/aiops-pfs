# M1 transport for M2 ground truth

This playbook stages infrastructure only. It does not start services, change
exporters, run the M2 importer or access PostgreSQL. M2 PR #75 supplies the
worker. The M1 adapter implements its version 1 wire format independently.
Use one sender only. No M2 code is copied into this branch.

## Data flow and permissions

* On node2, the five-minute oneshot runs its orchestration as root with the
  aiops-sync primary group and only the DAC read-search and UID/GID switching
  capabilities. It reads only finalized canonical UUID directories under
  `/srv/aiops/data/runs`. The allowlist is `run.started.ndjson`,
  `run.finished.ndjson`, `config.json` and `timeline.ndjson`. The last two
  are optional for historical runs. Known configuration hashes must match.
  Symlinks, hardlinked files, oversized records and malformed identities fail
  preparation. No original files, modes or ACLs change.
* systemd creates `/run/aiops-m2-sync` as root:aiops-sync mode 2750 and grants
  this path and the textfile collector as the service's only writable paths.
  The batch is rebuilt inside that directory with group-readable 2750
  directories and 0640 files. One flock in that same runtime directory spans
  snapshot preparation, all transfer attempts and the final complete marker.
  The orchestrator uses `runuser` for every rsync process, so SSH runs only as
  the locked, unprivileged aiops-sync account. It uses a dedicated key
  generated on node2, pinned Ed25519 trust, a connection timeout and bounded
  retries. No agent forwarding or password prompts are needed. A failed
  snapshot prevents transmission.
* On node0, aiops-ingest has a locked password and a root-controlled key
  restricted to node2's private IP and forced write-only rrsync with link
  munging and deletion disabled. The SSH shell only executes that command.
  The receiver sees `./` relative to `/srv/aiops/m2/incoming`. SSH supplies
  the connection timeout because rsync's contimeout is daemon-only. Protected
  arguments are incompatible with rrsync command inspection.
* The physical inbox is aiops-ingest:rssp 2750. Its setgid directories and
  0640 files give the M2 worker read access. A symlink at
  `/srv/aiops/m2/ground-truth/incoming` points to this sibling inbox. The
  existing private parent stays rssp:rssp 0700. The receiver cannot traverse
  the parent or access old snapshots. M2 mounts the logical path read-only.
  State, quarantine and metrics directories remain private to rssp.
* The sender writes `.sync-state.json` with state `syncing`, transfers
  unchanged evidence with delayed updates, then atomically replaces the marker
  with `complete` using the same sync ID, UTC timestamps and count of top-level
  importable UUID directories. Only the marker is intentionally replaced.
  Existing evidence is skipped. A failed upload after the first marker blocks
  import until a successful replay. M2 checks the inventory count and hashes.
  Treat incoming data as untrusted. The forced key does not make it immutable.
* CF6C (`88cf4ab0-130c-464b-80b0-e3dc54e69e1e`), the validation scenario and
  records marked validation or excluded are retained under `.audit/<uuid>/`
  with original bytes. They are outside M2's top-level inventory and count.
  Never approve their windows for training, validation or test. Interrupted
  runs retain their failed status for audit. M2 owns approval of eligible runs.

## Preparation after separate approval

Verify host identities over the trusted management connection. Supply
`m2_host_key` as the algorithm and base64 fields of node0's Ed25519 public key
in a protected variables file outside Git. Never put private keys in inventory.
Confirm the dedicated account names are unused or already managed here.
Check both hosts have the existing tools, mounted SSD and exporter project.
Ensure no other automation writes the inbox. The playbook rejects conflicting
paths and ownership. Check mode skips tasks requiring newly generated keys
and accounts and cannot prove remote authentication.

```bash
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/deploy-m2-sync.yml \
  --limit node0,node2 -e @/secure/m2-sync-vars.yml --check
```

Only after approval, apply without check mode. Independently verify the forced
key options, node0 reader access, resolved Docker bind source, unit definitions
and a one-shot transfer before scheduling. Review the marker count, source and
destination hashes and audit isolation. Never import stale files from another
sender. If a source is corrected or removed, stop scheduling, reconcile the
inventory with M2 and preserve the old inbox before rebuilding. A stale
additional UUID blocks the worker. Do not delete evidence to bypass the check.

## Observability and rollback

The staged Compose override must follow `compose.exporters.yml` on node0 and
node2. It adds only the textfile flag through the existing read-only /host
mount. Applying it requires a separate node-exporter maintenance window.
Target node-exporter alone with --no-deps and retain the override in future
rollouts. No cAdvisor or Prometheus change is required.

The node0 `aiops-m2-metrics.path` watches M2's atomic replacements of
`/srv/aiops/m2/ground-truth/metrics/ground_truth.prom`. Its service runs
as rssp and publishes only numeric aiops_ground_truth_* lines atomically to
`/var/lib/node_exporter/textfile_collector/ground_truth.prom`. Run the relay
once for pre-existing metrics after approval. Node2 publishes transfer success
and last attempt in aiops_sync.prom in the same host directory. Check for
missing or stale timestamps as well as errors. Snapshot or timeout failures
can leave old metrics. Import success is distinct from transport success.

Activation of the node2 timer, node0 path watch and M2 worker is separate
from installation. To suspend, stop scheduling new batches and let the
oneshot finish. Coordinate importer suspension with M2. Disable the path
watch and revoke the dedicated key if decommissioning. Preserve snapshots,
audit evidence and original permissions. Remove the override only during an
approved exporter rollout.

## Offline validation

Run `python3 -B -m unittest discover -s tests/infra -p test_m2_sync.py -v` and,
as root with `runuser`, `rsync` and `rrsync` installed,
`python3 -B -m unittest discover -s tests/infra -p test_m2_sync_service_context.py -v`.
The service-context smoke uses a root-only source directory, a setgid runtime
directory and an unprivileged forced-command receiver; it checks the completed
marker and verifies source permissions remain unchanged.
Real local rsync and rrsync use a temporary forced-command shim in place of
sshd. The worker test requires psycopg and the unchanged M2 package on
PYTHONPATH. It mocks database persistence and checks the marker, inventory,
audit isolation and metrics. Verify the four units with systemd-analyze,
the playbook with --syntax-check, and the merged Compose model with config.
