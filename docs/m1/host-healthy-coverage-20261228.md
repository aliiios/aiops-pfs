# Healthy host coverage audit — 28 December 2026

**Result: no qualified healthy host runs established for `s1.host`, `s2.host`
or `s3.host` from the inspected evidence.** Available Prometheus coverage is
useful, but cannot supply missing target-specific run provenance or healthy
labels. No experiments, imports, approvals, deployments or service changes
were performed. Baseline: main `7c26b5ee75e94020c25361a42697a5963a1bc108`.

## Requirements and scope

The [metric contract](../../contracts/metric.yml) requires seven host metrics,
15-second samples and UTC 60-second windows `(t−60s,t]`, with four expected
samples and at least three for M2's per-window minimum. The coverage objective
is **≥95% per metric**, not a combined average that hides a failing metric.

[M2 qualification](../m2/j10-qualification-20261227.md),
[dataset eligibility](../m2/datasets.md) and
[M3's evaluation protocol](../m3/evaluation_protocol_v1.md) require completed,
target-specific UUID runs, verified configuration provenance, independently
evidenced healthy conditions, approvals and chronological run-level partitions.
A lab-api run does not become a host run because host metrics exist at the same
time. Features must not be used to fabricate ground truth. Pending
[M3 #95](https://github.com/aliiios/aiops-pfs/pull/95) further rejects unapproved
training scenarios and phased/non-normal healthy labels; pending
[training/evaluation #97](https://github.com/aliiios/aiops-pfs/pull/97) still
requires an approved final dataset. These PRs are consumer requirements to
coordinate, not new deployed dataset acceptance inferred by this audit.

The retained M2 matrix has 174 entries, all `s3.lab-api` / `lab_api`, including
161 `candidate_healthy` intervals. We query **host observations over those
existing UTC intervals**, preserving their reference UUIDs and app-config hashes
without inventing host UUIDs or transferring their labels. This reuses the
[earlier lab-api audit](healthy-run-scrape-coverage-20261227.md); it neither
repeats that qualification nor substitutes its 99.9911% result for host coverage.

## Read-only inventory and provenance

At 17:52:14–17:52:20 UTC, checked the standard `/srv/aiops/data/runs` roots
on node0/node1/node2 and the seven existing `runs-*` staging roots on node0.
No inspected record targets any of the three hosts. Node2 has 207 UUID entries,
17 nonhealthy/interrupted/unfinished records retained for exclusion review,
and one UUID without startup metadata:
`ad39e3fc-4a61-4342-9b0b-4b6a662692b5`. An unrecorded start/end cannot certify
a fault-free interval. Node1 has no run root; node0's inspected staging records
are app-target evidence. Search scope is recorded in the inventory JSON files;
other paths, private external manifests and current PostgreSQL approvals were
not queried. M2 should reconcile any host evidence held elsewhere before
collecting replacement runs.

At 17:53:53 UTC, all three node-exporter targets are UP, and all seven loaded
host recordings report healthy evaluation. Loaded expressions match the
versioned producer after normalization of whitespace and label-matcher order.
Original loaded expressions, labels, scrape timestamps and queries are retained.
This establishes producer/target identity at collection time, not historical
host workload configurations. The app-config hashes in `intervals.csv` remain
explicitly scoped to the app reference runs; they do not verify host provenance.

## Per-metric raw coverage

Bounds: `2026-12-20T22:39:00Z` through `2026-12-27T18:48:00Z`, queried at
60-second steps. Each selected minute must lie entirely inside its reference
run. The 161 intervals contain **9,504 minute windows**, hence **38,016 expected
15-second samples per host/metric**. Each minute contributes at most four;
extra samples cannot inflate coverage. Missing observations are encoded as
`absent`, not fabricated metric zeros.

| Required metric | s1.host | s2.host | s3.host |
|---|---:|---:|---:|
| `cpu_pct` | 34,864/38,016 = 91.7088% | 91.7088% | 91.7088% |
| `ram_pct` | 34,864/38,016 = 91.7088% | 91.7088% | 91.7088% |
| `disk_pct` | 34,864/38,016 = 91.7088% | 91.7088% | 91.7088% |
| `net_rx_Bps` | 34,864/38,016 = 91.7088% | 91.7088% | 91.7088% |
| `net_tx_Bps` | 34,864/38,016 = 91.7088% | 91.7088% | 91.7088% |
| `net_err_ps` | 34,864/38,016 = 91.7088% | 91.7088% | 91.7088% |
| `uptime_s` | 34,864/38,016 = 91.7088% | 91.7088% | 91.7088% |

Counts/denominators are identical across all three hosts; the CSV retains every
host/metric separately. **The complete reference span fails the retrievable
95% objective.** This is not proof that originally collected samples failed:
retention is one week/35 GiB and the oldest retained timestamp was
`2026-12-21T12:00:03Z`. Thirteen old intervals now have no observations; one has
39 of 59 minutes (66.1017%). No historical host archive was supplied to recover
those samples. Do not reuse the original app-only sample counts as a host archive.

For each host, **147 intervals have 100% coverage for every required metric**
(8,677 minute windows; 34,708/34,708 samples per metric). Their bounds and
reference identities are individually retained. Every observed minute in this
audit has four recording samples; 788 minutes per host/metric are absent.
The partly retained interval adds another 39 observed minutes to the full-span
numerator. These are observation intervals, **not qualified host experiments**.

Exporter availability is checked separately with `count_over_time(up[60s])`
and `sum_over_time(up[60s])` for `job="node"`, by host target. Each returns
34,864/38,016 over the full reference span and 100% in the same 147 intervals.
Recording-rule evaluations are samples; the 60-second query points are
one-minute counts, not one raw sample each. Neither check proves healthy
workload semantics or valid/approved PostgreSQL feature rows.

## Fault absence and qualification limits

Compare reference intervals conservatively against the complete recorded
intervals of node2's nonhealthy/interrupted/unfinished runs, including baseline,
fault, recovery and validation-only CF6C. One reference interval,
`c1bb156e-f4ff-444e-8097-ef1d8f70d347` (`2026-12-25T23:12:10Z` to
`2026-12-26T00:12:11Z`), overlaps CF6C's recorded end at
`23:12:12.213366Z` by about 2.21 seconds. Its first counted minute begins at
23:13:00Z, so **none of the counted minute windows overlaps a known excluded
run**. This is a conservative activity overlap, not an inferred anomaly label
on every host. Of the 147 covered reference intervals, 146 have no whole-run
activity overlap in that inspected list.

Absence of overlap with recorded node2 activity does **not** establish absence
of unrecorded host faults, maintenance, restarts or concurrent workloads on
S1/S2/S3. There are no host-run schedules/phases/configurations proving those
conditions, and the missing startup record limits completeness. No host run
is qualified or approved by this report, even where coverage is 100%.

## Exactly what healthy host evidence is missing

First reconcile any existing target-specific host manifests with M2/M3. If none
exist beyond the inspected evidence, collect target-specific healthy runs for
all three hosts. The per-host/per-partition proposal below covers every audited
target independently. The existing protocol does not set a numeric per-host
quota or final target-to-partition allocation; M2/M3 must agree those decisions
before collection. These proposed counts are not additional contract requirements:

| Target / profile | Proposed healthy training | Proposed healthy validation | Proposed healthy held-out test |
|---|---|---|---|
| `s1.host` / `host` | ≥1 independent completed run | ≥1; M3 recommends ≥3 | ≥1; M3 recommends ≥3 |
| `s2.host` / `host` | ≥1 independent completed run | ≥1; M3 recommends ≥3 | ≥1; M3 recommends ≥3 |
| `s3.host` / `host` | ≥1 independent completed run | ≥1; M3 recommends ≥3 | ≥1; M3 recommends ≥3 |

That proposal is **nine initial collection slots**, or **21 runs** when
collecting one training run plus three validation and three test runs for each
host. Three is M3's initial evaluation recommendation, not a sufficient
statistical guarantee or an agreed per-host quota. The verified gap is zero
qualified runs for each target and no evidenced host-profile train/validation/test
allocation; the final minimum count depends on M2/M3's partition decision.
These are planned slots, not assigned UUIDs, labels, timestamps or approvals.

Use an existing supported healthy scenario such as `healthy_variable`, with
explicit host target/profile and representative legitimate workloads recorded
in its configuration. Do not inject faults or stress the stable hosts to satisfy
this request. If workload changes are needed, obtain owner approval separately.
A 60-minute observation run is a practical collection proposal, not a new
contract minimum. Retain sufficient contiguous minutes for history/horizon;
M2's existing proposal uses 360 s lookback + 300 s horizon = 660 s embargo.
Preserve whole runs and chronology; new runs cannot be backdated into old
partitions or silently appended to the immutable candidate dataset.

For each slot, retain UUID, UTC start/end, completed/exit-zero record, actual
host workload/exporter/rule/config snapshots with matching SHA-256, a complete
fault/maintenance exclusion log and raw canonical counts for all seven metrics
at ≥95% each. Require M2 valid/nonoverlapping feature windows and recorded
external approvals before dataset eligibility. Training healthy runs are
unphased; no baseline from a fault run is substituted for healthy training.
Collect and checksum samples before retention expires. Threshold-crossing disk
experiments, application healthy runs and CF6C do not fill these healthy host slots.

## Evidence, arithmetic and reproduction

[Evidence directory](evidence/host-healthy-20261228/) contains:

- `intervals.csv`: all 161 app reference UUIDs, UTC bounds, app provenance and
  overlap checks, with `qualified_host_run=False` throughout.
- `per-run-metric.csv`: 4,347 rows (161 × 3 × seven recordings plus two scrape
  checks), including capped numerator, denominator and observation histogram.
- `deficit-segments.csv`: 378 lossless ranges for non-full/missing observations;
  unlisted selected minutes have count four. No raw metric values are relabeled.
- `queries-and-live-rules.json`, `retention.json`, `summary.json`: exact PromQL,
  range/step, raw API response hashes, loaded-rule identity and collection times.
- `node*-inventory.json`, `source-sha256.json`: bounded inspected scope and
  repository input fingerprints. Raw Prometheus range response hashes are
  provenance only; full responses are not duplicated in Git.
- Stream-only read scripts and `verify.py`: reproduction and offline arithmetic
  validation. The scripts never install files on the servers.

All seven recording queries have this form (substitute the metric name):

```promql
count_over_time(aiops:cpu_pct{target_id=~"s[123]\\.host"}[60s])
count_over_time(up{job="node",target_id=~"s[123]\\.host"}[60s])
sum_over_time(up{job="node",target_id=~"s[123]\\.host"}[60s])
```

The read script receives `CANDIDATES` derived from the retained interval
CSV by `reproduce-prometheus.py`; it executes nine sequential, bounded queries
on node0's loopback API. Optional recollection writes a **new** local response:

```sh
python3 docs/m1/evidence/host-healthy-20261228/reproduce-prometheus.py > /tmp/host-new-response.json
```

`inventory-read.py` streams through `ssh nodeN 'sudo -n python3 -'` for each
host. Reproduction after further retention cannot recreate expired observations;
use the checksum-backed retained arithmetic rather than manufacturing values.
Offline verification from the repository root:

```sh
python3 docs/m1/evidence/host-healthy-20261228/verify.py
(cd docs/m1/evidence/host-healthy-20261228 && sha256sum -c SHA256SUMS)
```

Issue/dataset acceptance and M2/M3 review remain open. This report establishes
coverage bounds and missing evidence; it does not freeze a dataset or claim
model/forecast performance.
