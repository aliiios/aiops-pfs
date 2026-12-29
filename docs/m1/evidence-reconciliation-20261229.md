# M1 evidence reconciliation — 29 December 2026

Evidence only, based on merged main `78acff3`. The fixed cohort and SQL counts
reuse the **17:14:37 UTC gap-assessment snapshot**. Source artifacts were checked
at **17:25:39 UTC**; host history at **17:24:54–55 UTC**. No run was launched,
imported, approved or labelled, and no remote file or service was changed.

## Seventeen existing healthy runs

[Manifest](evidence/reconciliation-20261229/new-healthy-runs.json): 17 distinct
`s3.lab-api` / `healthy_variable` UUIDs, **1,003/1,003 valid one-minute windows**,
398,301 k6 HTTP requests, zero failed requests and zero dropped iterations.
Intervals run from **2026-12-28 23:34:43 UTC to 2026-12-29 16:36:25 UTC**,
with the original gaps between runs preserved. Each UUID has its own interval,
config hash, original start/end/config records, six artifact SHA-256 digests,
workload/Compose fingerprint checks and bounded k6 summary extracts.
All 102 artifact digests were stable across two reads. Configuration digests
also match the earlier gap inventory. The existing M2 parser accepts all 17
as completed `done` records; this is format validation, not an import.

At the fixed PostgreSQL snapshot these UUIDs were absent. All 24 UUIDs proposed
by [#103](https://github.com/aliiios/aiops-pfs/pull/103) were already `done` with
matching configuration hashes: do not repeat that import. Import state may
change after the snapshot; M2 must recheck UUIDs before any separately approved
transaction. No approval or dataset assignment is supplied by this evidence.

Feature quality, raw recording-sample coverage, exporter availability and
ground truth are separate checks. This increment measures no new raw scrape
coverage. Reuse [#84's 99.9911% result](healthy-run-scrape-coverage-20261227.md)
only for its original 161-run cohort; it does not extend to these 17 UUIDs.
Large logs and workload snapshots remain on node2 under the recorded UUIDs.

## Retrospective host qualification

Reuse [#100](host-healthy-coverage-20261228.md), including its archived actual
recording-sample coverage, producer expressions and target identities. Select
its 146 reference intervals with all seven metrics at least 95% covered and
no known whole-run fault overlap. Do not repeat the raw Prometheus audit.
The [438-row matrix](evidence/reconciliation-20261229/host-reference-intervals.csv)
joins those intervals to existing persisted host features and retained history.
**Reference application UUIDs are join keys, not host run UUIDs or host labels.**

| Target | Expected windows | Complete valid windows | Partial | References with opaque/unclassified admin events |
|---|---:|---:|---:|---:|
| `s1.host` | 8,618 | 8,618 | 0 | 146 |
| `s2.host` | 8,618 | 8,605 | 13 | 4 |
| `s3.host` | 8,618 | 8,618 | 0 | 12 |

Each reference/host has at least 95% valid windows. The 13
[partial s2 windows](evidence/reconciliation-20261229/s2-partial-windows.json)
have CPU counts below the minimum three: **12 have two, one has one**;
other counts are four.
Numeric feature values being present does not promote these rows to valid.
Keep them excluded. The count deficit is verified; its underlying source/jitter
cause is not established by these SQL rows.

Host-specific provenance was recovered for all three machines:

- Current node-exporter/cAdvisor container IDs, image digests, arguments,
  mounts, filesystem UUID, private interface/MAC identity and current boot ID.
  Exporters started on **19 December**, before these intervals, with zero
  recorded restarts. Their image digests agree across hosts.
- Deployed exporter Compose hashes match the repository. The node0 host-rule
  and M2 contract hashes match the reviewed producer/contract snapshots.
  These fingerprints and old mtimes strengthen continuity; they are not a
  complete historical configuration attestation.
- Retained systemd and sudo history was queried only over **21 December
  12:39:25–27 December 18:48:22 UTC**. Epoch-derived event times are UTC;
  `journal_boots` is retained verbatim and includes its displayed timezone.
  No retained direct Docker/containerd/core-network service transitions were
  found. Package logs contain no install/upgrade/remove/purge transactions
  on the reference dates. Daily apt timer activity still appears in journals.
- Routine backup/replication and traffic lifecycle activity is counted rather
  than declared a fault. Opaque administrator actions and unclassified
  commands remain unresolved. Command arguments, credentials and full journal
  messages are deliberately omitted.

[Retained fault-service events](evidence/reconciliation-20261229/known-fault-service-events.json)
add four boundary cautions beyond the artifact-only overlap check:

| Reference app UUID | Node2 event UTC | Interpretation requiring review |
|---|---|---|
| `66e10333-0a9c-431c-b7b8-82175b25da5d` | 21 Dec 16:57:09.241 | CPU service cleanup/accounting after the run's second-resolution boundary |
| `5306c61d-d6cf-45e7-b538-ba55fc54c289` | 24 Dec 19:49:11.281 | RAM service cleanup/accounting at the healthy interval's start |
| `94d6ab8d-a7bb-44db-bdbf-18da8b3007d5` | 26 Dec 22:07:42.129 | CPU service cleanup/accounting at the healthy interval's start |
| `769f04f3-5643-47cb-bd24-7e2653122f5e` | 27 Dec 12:48:21.086 | Outer RAM orchestrator exited 31 seconds into the reference interval |

The first three event pairs precede counted full-minute windows. The last
pair falls inside the window ending **12:49 UTC**. Service exit/accounting is
not proof that fault injection persisted, but whole-interval clearance is
not established. M2/M3 must resolve or explicitly exclude the affected scope;
this report neither trims intervals nor promotes them to healthy ground truth.

**Decision:** retrospective reuse is technically plausible and should precede
recollection. No host interval is formally qualified here. Missing evidence:
owner confirmation of historical workload/maintenance, disposition of opaque
administrator activity and cleanup boundaries, host-specific run provenance
acceptable to M2, and explicit M2/M3 approval. Retained logs/current schedules
cannot rule out deleted logs, direct process/Docker actions or external faults.
If those gaps cannot be closed, use #101's approved passive collection workflow
in a coordinated window; do not manufacture historical host metadata.

## Legacy UUID `ad39e3fc-4a61-4342-9b0b-4b6a662692b5`

[Recovered record](evidence/reconciliation-20261229/legacy-ad39e3fc.json):
`run.ndjson` identifies `s3.lab-api`, scenario `healthy_low`, status `done`,
**19 December 19:52:52–20:12:53 UTC**. `k6.log` reports 2,401 requests,
zero HTTP failures and zero dropped iterations. Its recorded hash
`93e5ee64…dfd438c` exactly matches `lab/k6/healthy.js` in commit
`1f69da13dd612855677c56b2f4dcf77849305b6e`: it fingerprints the old script,
not today's `config.json` contract.

The directory has only `run.ndjson` and `k6.log`; canonical start/end/config
files are absent. Thus #100's conservative missing-start finding and #101's
`unresolved_run` guard are a **legacy-format mismatch**, not evidence of a
currently running fault. No open file descriptors or Docker bind references
were found at the source check. The original execution command is unavailable;
do not infer a canonical exit code or image/Compose configuration. Its interval
also predates retained PostgreSQL features, which start 20 December 17:46 UTC.
It remains excluded and cannot supply qualified feature windows.

Safe remediation, **not applied**:

1. Have the producer and M2 approve an explicit legacy/audit-only disposition,
   linked to this record and its two artifact digests. Preserve original bytes,
   ownership and timestamps; do not synthesize canonical records or import it.
2. In a separately approved window, recheck no process/container references it
   and no writer is active. Verify source hashes still match. If it is active
   or changed, stop the remediation and investigate.
3. After separately authorizing a storage-path change, move the intact directory
   by a non-overwriting atomic rename on the same SSD into an approved audit
   root outside `/srv/aiops/data/runs` (for example `/srv/aiops/data/run-audit`).
   Record old/new paths and verify both artifact hashes after the move. Keep
   that archive permanently excluded from automatic import/collection scans.
4. Re-run read-only inventory/conflict checks. Retain the audit record and
   archive; do not delete evidence, weaken #101's guard or silently add an
   exemption. Without that approval, leave the directory and guard unchanged.

## Preserved policies, monitoring and validation

[Policy/source fingerprints](evidence/reconciliation-20261229/boundaries-and-sources.json)
preserve the proposed J10 train end **21 December 15:00 UTC**, validation end
**26 December 20:30 UTC**, **660-second embargo**, four reserved held-out UUIDs
and CF6C exclusion. The 17 new runs are later than validation, remain unassigned,
and do not extend the reserved test set. Published pilot dataset boundaries
and files remain unchanged. M3's held-out non-use confirmation remains pending.
No model fitting, calibration or held-out evaluation was performed here.

The successful #82/#88 reload at **29 December 17:01:01 UTC** is retained as
separate operational evidence: 12 UP targets, 19 healthy recording rules,
three healthy M4 alerts and unchanged container/TSDB. It postdates all 17
completed runs and all 146 reference intervals. The gap assessment observed
64 ETL lag-gauge samples at 17:01:04–17:16:49 UTC, p95 zero seconds; those
repeated short-period gauges do not replace #102/#103's scoped per-window
commit-lag evidence or establish healthy ground truth for historical runs.

Offline verification, from the repository root:

```sh
python3 -B docs/m1/evidence/reconciliation-20261229/verify.py
(cd docs/m1/evidence/reconciliation-20261229 && sha256sum -c SHA256SUMS)
```

The verifier checks original metadata hashes/M2 parsing, all 17 UUIDs,
fingerprints/counts, all 438 host joins, UTC denominators, preserved partial
windows, policy exclusions and legacy script provenance. The bounded
[SQL](evidence/reconciliation-20261229/qualification-readonly.sql) and
[inputs](evidence/reconciliation-20261229/sql-inputs.json) reproduce availability
in a READ ONLY transaction; later snapshots may differ. Evidence fingerprints
identify preserved bytes, not authenticity beyond the recorded collection.
