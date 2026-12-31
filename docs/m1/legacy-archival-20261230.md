# Legacy run archival receipt — 30 December 2026

**Completed with explicit owner authorization**, after the reviewed #104/#114
preconditions. UUID `ad39e3fc-4a61-4342-9b0b-4b6a662692b5` remains legacy,
audit-only and excluded from automatic ingestion and scientific qualification.
Repository baseline: merged main `03af491`.

## Verification and operation

The initial node2 check at21:09:48 UTC found the source present and the proposed
archive absent; no prior archival had occurred. Revalidation confirmed:

- Both original artifact digests and sizes matched the existing #104/#114 evidence.
- PostgreSQL `experiment_runs` contained **zero** rows for the UUID in an explicit
  READ ONLY transaction at21:11:19 UTC. No database write or import was performed.
- The deployed approval catalogue had no reference to the UUID and retained SHA-256
  `e939a2e36a531fb0bebca03f71912fb1257463f89ff0cbd350be8757e3a65408`.
- Both published dataset versions on node0 and their node1 consumer copies had
  **32/32 verified file checksums**, with no UUID reference. The reference receipts
  enumerate exact paths and digests. The check covers the published versions found
  in the documented producer/consumer dataset roots, not arbitrary personal files.
- Repeated root-level process FD/cwd/root/argv inspection found no reference to the
  UUID and no active sender. There was no direct or writable ancestor container
  mount. The two `/` ancestor mounts belong to read-only node-exporter/cAdvisor;
  they are not evidence of an active writer. Normal healthy traffic did not refer
  to the legacy directory and was left running.

At **2026-12-30 21:13:07.573400–21:13:07.737484 UTC**, M1 held the existing
scenario lock, rechecked all source metadata and live references, created the
private root-owned audit parent (0700), and renamed the **intact directory**:

```text
node2 source:      /srv/aiops/data/runs/ad39e3fc-4a61-4342-9b0b-4b6a662692b5
node2 destination:/srv/aiops/data/run-audit/ad39e3fc-4a61-4342-9b0b-4b6a662692b5
```

The operation used Linux `renameat2` with `RENAME_NOREPLACE`, without copying,
replacement, deletion or metadata synthesis. Both parent directories were fsynced.
Source and destination are on the same device2081; directory inode13369347 is
unchanged. The destination is outside the scenario/source scan, host-run scan and
M2 incoming scan. No scan-root configuration or guard exemption was changed.

| Artifact | Bytes | SHA-256, identical before/after |
|---|---:|---|
| `run.ndjson` |265| `bc46fdc4c989468191d67a3b81deba9427f1eb76d517d5da182d0d5b55085fc2` |
| `k6.log` |157196| `8ccfe774c7f4fa8d8ee2ab17a81786ae446a1e080cd5f74769197a65e448a0f1` |

Both files preserve UID/GID20098:20098, mode0664, device, inode, size, **atime,
mtime and ctime**, exactly. Checks used `O_NOATIME` to avoid changing access times.
The directory preserves UID/GID20098:20098, mode0775, inode, atime and mtime. Its
ctime changed as the expected filesystem rename effect; no attempt was made to
forge or reset it. Parent0700 makes the archived evidence private without changing
its original ownership or permissions. Privileged audit access remains available.

## Post-archival state and M2 handoff

The source is absent and the archive is present. The unchanged merged
healthy-host admission probe at21:13:50 UTC returned **zero findings** for its
1020-second observation horizon. This removes the legacy-format scan blocker;
it is not authorization to collect data or evidence of scientifically qualified
healthy periods. The malformed canonical fields were not reconstructed.

At21:13:55–21:13:58 UTC, node0 importer timer and node2 sender timer remained
**disabled/inactive**; normal node2 traffic remained enabled/active, PID2547412.
No experiment was interrupted, no traffic or monitoring service was restarted,
and no synchronization timer was activated.

[Checksum-backed receipt and verification](evidence/legacy-archive-20261230/)
retain complete nanosecond timestamps, ownership, modes, inode/device identity,
reference checks and unit states. A durable remote receipt also exists on node2:

```text
/srv/aiops/data/run-audit/archival-ad39e3fc-4a61-4342-9b0b-4b6a662692b5-20261230.json
```

The committed receipt adds that remote receipt path as a local handoff field;
original evidence bytes are not stored in Git. M2 should reference the archived
path and this receipt for audit only. No SQL row, approval, label, dataset boundary,
held-out run,660-second embargo or CF6C disposition was changed. The archive must
remain outside every automatic import/collection scan.

Any reversal requires separate M1/M2 coordination, revalidated digests/references
and a non-overwriting same-filesystem rename into an **absent** original path.
Do not delete either evidence or receipts, and do not perform an automatic reverse
rename if another process has created the source path.

## Offline validation

```bash
cd docs/m1/evidence/legacy-archive-20261230
sha256sum -c SHA256SUMS
python3 verify.py
```

These commands verify only the saved receipts and never modify a server. Earlier
[reconciliation](evidence-reconciliation-20261229.md) and
[#114 preflight](../m2/sync-activation-preflight-20261230.md) remain immutable
historical snapshots; this receipt records their later authorized disposition.
