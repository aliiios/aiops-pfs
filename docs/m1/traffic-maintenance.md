# Bounded traffic maintenance for supervised #77 synchronization

Implemented for review, **not deployed or activated**. Synchronized main baseline `0fb3bee`
includes merged #110, #114 and #117. No synchronization/import timers or PostgreSQL writes are invoked
by this development task.

## Cause and admission contract

The traffic service calls `run-cycle.sh`, which creates a UUID and runs a complete
60-minute workload. `Restart=on-success` and `RestartSec=5s` immediately start its
successor. Polling for an empty interval or stopping the service after a guessed
completion time can interrupt the successor. There was no reviewed maintenance
control before this change.

The new root-owned `lab/k6/maintenance.py` serializes requests and admissions with
one short flock under private persistent `/var/lib/aiops-traffic-maintenance`:

1. A cycle allocates an in-memory UUID, then calls `admit` **before mkdir/config/start
   evidence**. The guard records the admitted UUID and shell PID. A concurrent
   maintenance request either sees that admission or wins first; no ambiguous
   second cycle is admitted. Manual `run-cycle.sh` calls use the same guard.
2. A maintenance request does not stop, restart or signal traffic. The admitted
   cycle finishes with the existing exit trap and unchanged metadata contract.
   `complete` fsyncs the actual terminal record/directory before clearing admission;
   uncertain, missing or foreign completion retains the guard for operator review.
3. A successor encountering the lease exits75 before creating any evidence.
   `SuccessExitStatus=75` and `RestartPreventExitStatus=75` leave the service inactive
   successfully. No polling process, sleeping workload or interrupted-run record is
   created for this hold. Other failures retain their existing semantics.
4. Before the request is accepted, an independent systemd restoration timer must
   already be armed for the **same token, UTC deadline and exact helper command**.
   Numeric D-Bus deadlines avoid timezone/locale parsing. Requests have a bounded
   60–7200-second horizon and cannot extend or replace an existing lease.
5. At restoration time, the helper disables **future sender timer** executions,
   clears admission, and idempotently starts normal traffic. It never stops a sender
   oneshot or an active healthy workload. PostgreSQL/importer and relay-path control
   remain with the coordinated S1 owner; no remote credentials are introduced.
   Durable release intent survives interruption between clearing the lease and
   starting traffic. The restoration unit retries failures up to three starts,
   with70s start/10s stop timeouts and5s between retries. Allow **five minutes** for
   the complete bounded attempt budget; persistent host/systemd failure requires
   operator recovery, never a fabricated successful restoration claim.
6. A stale token cannot release a newer lease. Expired/corrupt controls remain
   fail-closed if the independent recovery action fails. **A reboot never clears
   the lease/admission/release intent:** these live on persistent storage, and the
   service requires that mount. A changed boot identity blocks automatic release,
   including an old `admission_open` release intent. The transient restoration timer
   may be lost, but that cannot authorize a new experiment. M2 must first reconcile
   the frozen batch and both schedules using the procedure below. The common
   healthy-host conflict helper recognizes both lease and release-intent markers,
   so reviewed collectors/scenarios using its updated copy reject maintenance.

No historical run files are changed by the maintenance helper; its only mutation-free terminal operation is fsync. Failed preparation is handled
by control-state receipts, without creating terminal records. Leases/control files live outside run roots.
Installation updates the existing deployment playbook and service without adding
a restart operation. Deploying a reviewed version still needs explicit approval.

## Stable inventory handoff

After the current run finishes, request `inventory` once. It refuses a current
admission, any running k6 generator, a running/unknown sender, an expired lease,
unresolved canonical runs, symlinks, identity/status errors or config-hash drift.
It takes the existing scenario flock while taking two identical metadata reads.
It runs the **unchanged #77 `m2_sync.capture` selector** on private disposable copies,
then calls the **real M2 `ground_truth_worker.validate_complete_run`** for every
active/importable run. M2 code and pinned dependencies are staged read-only in a
dedicated asset directory/venv; no connection or import function is executed.
The report includes the parsed M2 record for importable UUIDs, the exact `.audit/`
transport path for CF6C/validation/profile/exclude flags, and null transport paths
for legacy/unstarted directories. Audit-only runs are never presented as worker
inputs. An M2 rejection or incomplete canonical record prevents publication.
The report contains exact per-UUID config/start/finish/timeline SHA-256 values,
legacy noncanonical evidence explicitly marked excluded, the lease deadline and
SHA-256 of the canonical inventory JSON. It publishes atomically and durably to a
**fresh path outside the run root**, with no overwriting. Existing legacy folders
are never moved, repaired, hidden or labelled by this workflow.

This closes the automatic traffic producer only. All other producers/maintenance
must be excluded through the existing three-node conflict checks and coordination;
manual tools that bypass the admission guard are not implicitly safe. Before each
sender activation and M2 import, reconcile the frozen report against source,
receiver and SQL inventories. Never infer M2 authorization from report creation.
Additional runs, including the one allowed to finish, need explicit M2 approval.

## Next coordinated window — prepared commands, not scheduled

The previous 20:30–21:00 window is **not extended** by this PR. Agree a new window
and ensure the current healthy run's natural completion fits before the first
cycle. Set restoration **start** at least five minutes before the hard restoration
end. Reserve enough time for two transfer/import cycles and validation; otherwise
release the lease and choose a new window.

1. After review/merge and explicit deployment approval, stage the updated traffic
   files using existing `deploy-traffic.yml` with `traffic_start=false`. This copies
   files and reloads systemd; it does not restart the active service. Do this well
   before its completion. The deployment refuses any old volatile or persistent
   transaction/admission markers: reconcile them first, never erase or silently
   migrate them. It stages unchanged M1/M2 modules and existing pinned M2 dependencies
   in an isolated venv before the wrapper. Confirm the helper/unit/script hashes, loaded exit75
   settings, root-owned paths, normal traffic enabled/active and fresh monitoring.
   An already-running pre-change cycle may have no admission ledger; Docker/process
   checks still block inventory until it finishes. Never invoke ordinary stop to
   obtain quiescence. Deploy updated conflict-helper copies before other collectors
   or scenarios are considered safe around maintenance.
2. Generate a fresh canonical maintenance UUID locally, agree the UTC restoration
   start/end with M2, then use (replace both uppercase placeholders):

   ```bash
   ansible-playbook -i infra/ansible/inventory.ini infra/ansible/traffic-maintenance.yml \
     --private-key ~/.ssh/project1 \
     --ssh-common-args='-o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o UpdateHostKeys=no' \
     -e traffic_maintenance_approved=true \
     -e traffic_maintenance_token=MAINTENANCE_UUID \
     -e traffic_maintenance_deadline=RESTORATION_START_UTC
   ```

   The request returns immediately, reporting any admitted run. No active experiment
   is terminated and no synchronization timer is activated. The independent timer
   was armed first. If the request fails, it leaves admission open; its unused
   token-specific restoration timer is a no-op, not an activation.
3. Later, without continuously waiting, inspect status through Ansible:

   ```bash
   ansible node2 -i infra/ansible/inventory.ini --become \
     --private-key ~/.ssh/project1 --ssh-common-args='-o IdentitiesOnly=yes' \
     -m ansible.builtin.command -a \
     '/usr/bin/python3 -IB /srv/aiops/project/lab/k6/maintenance.py status'
   ```

   Require no current admission, no k6 process, the real admitted terminal record,
   the traffic unit inactive after exit75, the restoration timer waiting and enough
   time remaining. Do not delete a stale current.json or invent a finish record to
   bypass a failure.
4. Create a private report directory outside `/srv/aiops/data/runs` under the
   authorized staging procedure, then request the frozen inventory:

   ```bash
   ansible node2 -i infra/ansible/inventory.ini --become \
     --private-key ~/.ssh/project1 --ssh-common-args='-o IdentitiesOnly=yes' \
     -m ansible.builtin.command -a \
     '/usr/bin/python3 -IB /srv/aiops/project/lab/k6/maintenance.py inventory --token MAINTENANCE_UUID --output /srv/aiops/sync-maintenance/FRESH_REPORT.json'
   ```

   M2 verifies the inventory digest, every source/receiver checksum, SQL row versions
   and the exact newly authorized batch. The old20/22-run receipt is historical;
   never silently expand it. CF6C stays audit-only; held-out/embargo/dataset boundaries
   and run qualification remain unchanged.
5. Refresh and verify the common S1/S2 backup through the existing
   [backup/replication runbook](../m2/backup_restore.md), including ciphertext hashes,
   manifest/tables/cursors. Complete restricted SSH/permissions/concurrency checks,
   12 UP targets,19 healthy recordings,three healthy M4 alerts and fresh15 numeric
   textfile series. No writes are allowed until all preflight checks pass.
6. During the new authorized window only, relay path on S1 first, sender timer on
   S3 second, using [the existing #77 procedure](m2-sync.md) and
   [#114 generation gates](../m2/sync-activation-preflight-20261230.md). Do not activate
   the importer: M2 first verifies a complete stable marker, exact UUID set,
   checksums and fresh metrics. M2 separately activates the importer and preserves
   its transaction/replay receipts. A skipped cycle does not count as success.
7. After two validated cycles or any discrepancy, M2 disables its importer timer;
   M1 disables the sender timer, leaving in-flight oneshots to finish. M1 restores
   the relay path to its agreed initial state. Coordinate this **before** automatic
   restoration starts. The independent node2 restoration action also disables the
   sender timer as a final cutoff, without killing transfers or writing SQL.
8. To restore early after M2 has stopped import scheduling, use:

   ```bash
   ansible node2 -i infra/ansible/inventory.ini --become \
     --private-key ~/.ssh/project1 --ssh-common-args='-o IdentitiesOnly=yes' \
     -m ansible.builtin.command -a \
     '/usr/bin/python3 -IB /srv/aiops/project/lab/k6/maintenance.py release --token MAINTENANCE_UUID'
   ```

   Verify normal traffic active, a newly admitted UUID with real requests, lease/
   release intent absent, sender/import timers disabled, healthy monitoring and
   preserved source/inbox evidence. Inspect the restoration service journal on any
   failure; never kill an active experiment or erase control/evidence to force a
   successful claim. No automatic rollback SQL is performed.

## Validation scope

Offline regressions cover admission/request races, no successor evidence, normal
terminal preservation, independent-timer/deadline prerequisites, stale-token refusal,
interrupted atomic publication/restoration replay, stable inventories, checksum
mismatch and no-overwrite reports. Shell/systemd/Ansible syntax and existing common
admission/scenario suites are run before publication. Live pause/restoration and
coordinated two-cycle synchronization remain pending separate approval.

## Failed preparation and reboot reconciliation (M2 review)

The EXIT/TERM/INT traps now precede mkdir, workload copy, Compose rendering and
image inspection. If preparation fails before canonical start publication, the
trap calls `recover-preparation` as the verified owning shell. There is no invented
start, finish, duration or failed experiment. Its leftover files are preserved
byte-for-byte and remain non-importable. A durable control receipt records their
hashes before admission is cleared. PID plus process-start ticks and boot identity
prevent PID-reuse confusion.

After SIGKILL/host loss, an operator may call the same command without `--parent`:

```text
/usr/bin/python3 -IB /srv/aiops/project/lab/k6/maintenance.py recover-preparation --run-id UUID
```

It refuses a live owner, any generator, any other process FD/cwd/root/argv reference,
changing files, symlinks, a foreign UUID, or canonical start/finish evidence. If a
canonical experiment started, preserve it and use coordinated scenario recovery;
this path is deliberately unable to turn an unfinished experiment into a valid
terminal. Repeated recovery uses the durable control receipt and does not rewrite
source files. Normal `complete` still requires the actual terminal record.

After a reboot, keep traffic, relay and both schedules closed. Recover a dead
preparer only if the above checks pass. Use `inventory ... --reboot-review` to
publish a fresh **review-only** inventory under the matching durable lease or
persisted release intent. If `lease.json` was already deleted when release was
interrupted, the previous-boot `releasing.json` is the authoritative hold. This
works both before and after its old `admission_open` field was written; that field
cannot authorize admission on a new boot. The fallback is restricted to explicit
`--reboot-review`, a changed boot and the matching token. Ordinary inventory and
a same-boot release intent cannot become a replacement pilot lease. Inventory
publication alone never clears the intent or restarts a producer. Require
the local sender timer/service disabled and inactive. This does not open admission
or renew the old window. M2 must approve its exact inventory digest and reconcile
the node0 generation and SQL state without bypassing normal import/approval rules.

The dedicated controller playbook obtains live node0 importer timer/service state,
reads the complete generation marker twice, and writes a fresh root-only receipt
binding the current node2 boot, token and **M2-provided** approved source digest:

```bash
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/reconcile-traffic-maintenance.yml \
  --private-key ~/.ssh/project1 --ssh-common-args='-o IdentitiesOnly=yes' \
  -e traffic_reconcile_approved=true -e traffic_maintenance_token=MAINTENANCE_UUID \
  -e traffic_m2_approval_ref=ACTUAL_M2_BATCH_APPROVAL \
  -e traffic_m2_approved_inventory_sha256=M2_APPROVED_SOURCE_DIGEST
```

The helper independently verifies local sender scheduling/service shutdown, current
boot, complete generation UUID, node0 importer shutdown proof, receipt freshness
(max120s), and the actual M2-validated source inventory digest. A proof of approval
cannot be generated by merely computing an inventory digest: M2 must supply the
reference and approved digest. Reconciliation authorizes only a later explicit
release; it starts no service and activates no timer. Release rechecks the source
digest against that proof. Another reboot invalidates the boot-bound proof again.
An expired UTC window is not extended: restore traffic explicitly after accepted
reconciliation, or coordinate an entirely new pilot.

The dependency environment is for validation only, with no PostgreSQL credentials
or database calls needed. Infrastructure CI covers the standard-library lifecycle;
Data CI reruns these same regressions with installed M2 dependencies, mandatorily
exercising the real worker consumer and its subprocess adapter. Source metadata,
contracts, transport implementation and M2 importer code are unchanged.

Review-fix validation:35 maintenance tests pass with M2 dependencies installed,
including real-consumer rejection/acceptance, subprocess validation, exact audit
flags, rebooted open intents, both-schedule/source-proof failures, real Bash
preparation failures and uncertain-process refusal. Full offline suites pass:
128 lab,127 infrastructure (one environment skip),241 M2 (ten opt-in database
skips), plus31 reused admission regressions after the compatibility-marker update.
All three Ansible playbooks, Bash and systemd syntax checks pass. Live deployment,
reboot/recovery acceptance and pilot qualification remain separately approved work.

Remaining M2 review regression: interruption after lease deletion is exercised on
both sides of the admission-open write. The tests generate a reboot-only inventory
with the real M2 consumer, reject ordinary/wrong-token publication, bind M2's fresh
approval and both shutdown proofs, and verify that only explicit accepted release
can start normal traffic. Existing evidence stays byte-identical and synchronization
is never enabled. Latest main is synchronized while preserving both real-consumer
CI steps and the legacy archival documentation.

Latest interrupted-release validation:38 maintenance tests (including both
real-consumer reboot recovery paths) pass. Full merged suites pass:131 lab,
160 infrastructure (one environment skip) and241 offline M2 (ten opt-in database
skips). All six affected Ansible playbooks, Bash/systemd syntax, both preserved
consumer CI steps and archival receipt/reference checks pass. No live recovery,
producer restart, deployment or scheduling change was performed by these tests.
