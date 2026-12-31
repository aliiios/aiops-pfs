# S1 PostgreSQL / ETL resource-budget audit — 31 December 2026

Issue [#3](https://github.com/aliiios/aiops-pfs/issues/3), following M2's merged
[#118](https://github.com/aliiios/aiops-pfs/pull/118). Repository baseline:
`765a94b5a21eb08ee4197e44790fea92b2102b68`. **Read-only live audit; CPU/RAM
correction implemented locally; deployment and load acceptance pending.**

## Requirements and units

[M2 PLAN](../m2/PLAN.md) supplies the PDF page-4 budgets: PostgreSQL 3 vCPU,
8 Go memory, 40 Go storage; ETL 1 vCPU, 2 Go memory, 2 Go storage. The versioned
[source record](evidence/s1-resource-budget-20261231/budgets.json) fingerprints
that document and records its PDF SHA-256. The original PDF was unavailable at
its documented local path; this audit relies on M2's merged transcription,
not an independent rereading of the PDF.

The candidate expresses **Go as decimal GB**, explicitly: 8,000,000,000 and
2,000,000,000 RAM bytes. One CPU means one core of CFS runtime, rather than one
percent of the whole host. These are hard ceilings, not reservations. M2 should
confirm the byte convention before activation; Docker's `8g`/`2g` would instead
mean GiB (8,589,934,592 / 2,147,483,648 bytes). No accepted deviation is invented.

## Verified live state

Primary capture **17:04:56.551819–17:05:07.061846 UTC**; supplemental storage
and scrape metadata at **17:06:54.285287 UTC**. Both captures used existing
management SSH, selected Docker/cgroup fields and the existing Prometheus API.
No SQL, container exec, settings reload, restart, transfer or experiment occurred.
Filesystem size walks used idle I/O priority, nice 19 and a 15-second timeout;
the collector skips them if a local observation/fault unit is active. None was
active in this capture; this is not a three-node fault-absence qualification.

| Service | Required CPU / RAM | Effective live controls | Proposed local Compose correction |
|---|---|---|---|
| PostgreSQL | 3 cores / 8 GB | Docker CPU/memory fields zero; leaf and parent `cpu.max=max`, `memory.max=max` | `cpus: 3.0`, `mem_limit: 8000000000` |
| ETL | 1 core / 2 GB | Same: no service-specific CPU or RAM ceiling | `cpus: 1.0`, `mem_limit: 2000000000` |

The audit follows **all ancestors** to the cgroup-v2 root: neither parent
supplies a missing CPU/RAM quota. Both effective cpusets are `0-31`; the host
has 32 logical CPUs and 134,883,995,648 physical RAM bytes. At capture,
131,679,182,848 RAM bytes were available. Therefore low current usage does not
establish a 3/1-core or 8/2-GB quota. The same distinction applies to Docker stats
showing host-sized memory.

Both containers have `MemorySwap=0` and `memory.swap.max=max`; host swap is
8,589,930,496 bytes. Docker has no explicit PIDs setting, while the leaf cgroup
actually caps PIDs at **154,270**. That effective system default is not an
M2-approved process budget. Swap and process policies still require M2 decisions;
the candidate changes only the four confirmed CPU/RAM fields. It leaves
`memswap_limit` unset. With a memory limit, Docker's standard default permits
combined RAM+swap up to twice that limit: PostgreSQL 16 GB combined / 8 GB
swap, ETL 4 GB combined / 2 GB swap, subject to actual host availability.
Those candidate defaults are **not live-verified** and do not disable swap.
M2 must review that consequence or choose an explicit swap policy before activation.

### Observed usage and its limits

| Measurement | PostgreSQL | ETL |
|---|---:|---:|
| Mean CPU cores over ~10.08 seconds | 0.014811 | 0.000256 |
| Cgroup memory.current at second sample | 93,609,984 B | 28,639,232 B |
| Cgroup working set at second sample | 53,620,736 B | 28,491,776 B |
| Cgroup memory.peak counter at capture | 130,420,736 B | 55,881,728 B |
| Observed PIDs | 7 | 2 |
| Sampled 24-hour maximum one-minute CPU rate | 0.035528 cores | 0.041924 cores |
| Sampled 24-hour maximum memory usage | 104,570,880 B | 43,008,000 B |
| Raw samples for each selected CPU/memory series | 3,859 / 5,760 | 3,819 / 5,760 |

CPU uses the delta of cgroup `usage_usec` divided by the actual monotonic
interval. Working set subtracts `inactive_file`; neither value is process RSS.
`memory.peak` is a kernel counter with an unmeasured reset history, not a
24-hour aggregate. CPU PromQL uses `rate(...[1m])` and a one-minute subquery
step; memory maxima use raw retained gauges. Exact selectors, UTC evaluation
timestamps, counts and responses remain in [node0.json](evidence/s1-resource-budget-20261231/node0.json).

The 24-hour queries end at **17:05:06.868 UTC**, selecting the current container
IDs and their actual labels. Expected samples use the verified 15-second
cAdvisor scrape interval. Their retained series fractions are **67.00% / 66.30%**,
below 95%; they cannot rule out unobserved peaks or establish a representative
full-load maximum. These are resource-series observations, **not whole-exporter
availability, canonical recording-rule coverage, or qualified healthy windows**.
No artificial load, backup or competing query workload was generated to size caps.
M2 must still validate backup/ingestion/ML/API concurrency, connection memory,
latency and ETL backlog under the approved limits.

All eight other running node0 containers have finite configured caps totaling
**5.5 cores / 8,858,370,048 RAM bytes**. With the candidate, the ten-container
ceiling totals become **9.5 cores / 18,858,370,048 RAM bytes**, below host capacity.
This is a sum of configured ceilings, not reserved capacity or measured peak load;
host processes, filesystem cache and swap still need operational headroom.

## Storage capacity, occupancy and quota gap

PostgreSQL's existing named volume `aiops-m2-s1_postgres_data` still mounts at
`/var/lib/postgresql/data`, backed by
`/srv/aiops/docker/volumes/aiops-m2-s1_postgres_data/_data`. Its backing filesystem,
Docker root and `/srv/aiops` are the **same ext4 `/dev/sdc1` mount**:

- Total: **471,415,693,312 B**; available to non-root: **439,969,501,184 B**
  (~439.97 GB / 409.75 GiB); allocated filesystem blocks: **7,424,315,392 B**.
- PostgreSQL data directory allocated blocks: **89,026,560 B** (~89.03 MB).
- M2 backup directory allocated blocks: **1,414,021,120 B** (~1.41 GB).
- ETL has **no persistent data mount**; its rootfs is **152,256,512 B**, including
  an **8,192 B** writable layer. Rootfs/image accounting is not extra free space.

Available capacity exceeds 40 GB + 2 GB, and present footprints fit the budgets.
The shared free-space figure must **not** be added once per service, treated as
reserved space, or reported as a 40-GB PostgreSQL volume / 2-GB ETL quota.
No such per-service limit is declared in Compose/Docker; `StorageOpt` is unset
and the observed mount options are `rw,relatime`, without a quota policy provided
for these services. CPU/RAM caps do not constrain WAL, backups, logs or rootfs
growth. Docker uses the containerd overlayfs snapshotter, so a speculative
`storage_opt.size` is not a verified correction for this ext4 deployment.

M2/M1 still need to agree whether storage budgets cover logical database data,
WAL, backups, ETL image/writable layer and logs; define retention/growth alerts,
reserve/headroom and an enforceable storage-allocation mechanism. Any dedicated
filesystem/project-quota or migration requires separate review and approval.
This PR neither shrinks/moves the existing volume nor invents a tmpfs substitute.

## Configuration preservation and activation gates

Only CPU and RAM fields change in [data/compose.s1.yml](../../data/compose.s1.yml).
The [original source](evidence/s1-resource-budget-20261231/compose-before.yml)
and regression preserve project/volume identities, networks, private port binding,
images, environment references, TLS-facing topology, health checks, logging,
ETL batch/cycle parameters and stop grace period. The implicit swap-default consequence is documented above; explicit PIDs/
storage quotas and PostgreSQL tuning remain unchanged.

Live source fingerprint **7cdbdd21ca154a6eb751ba76132fa90965a4bdfbb2cb54c00724edffda038ed7**
differs from baseline repository source
**0751c2cf207f0e107d8ac47db887836f2c75ca2a58ce6a1d9f0a83d9d4c1d7d1**.
This is a **drift gate**, not evidence that deployed public settings are identical
or that the whole source file can safely overwrite production. No secret-bearing
environment or runtime file was copied into the evidence. M2 must reconcile its
reviewed runtime configuration/overrides before activation, merging only the
reviewed cap fields while preserving TLS/HBA, bindings and the existing volume.

After review and explicit deployment approval, follow M2's existing
[backup and deployment procedure](../m2/deployment-s1.md): confirm a verified
backup, approved window, unit convention/swap/PIDs policy and unchanged volume;
validate the complete candidate with protected environment inputs and coordinate
any recreation with M2/M4. Rollback uses the saved prechange configuration with
the same volume; it must not restore/delete data or run `down -v`.

Acceptance after activation must inspect Docker **and ancestor cgroups**, check
3/1-core and 8/2-GB ceilings, OOM/throttling/PIDs counters, volume/container identity,
ETL successful fresh cycles and lag, PostgreSQL/ML/M4 connectivity, and all
12 targets / 19 recordings / 3 M4 alerts. Storage enforcement and representative
peak-load acceptance remain pending even if CPU/RAM activation passes.

In this audit identities/restart counters were unchanged, both containers were
healthy with zero OOM events, all 12 targets were UP and all 22 rules healthy.
ETL's latest reported cycle was 0.072229 s, ingestion-lag gauge 0 s and database
probe 1. These point observations are not a p95-lag acceptance measurement.

## Reproduction and validation

From a reviewed checkout, the collectors can be streamed through existing SSH
and sudo into Python stdin; they write only their report to the controller:

```bash
ssh -i ~/.ssh/project1 -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes \
  -o UpdateHostKeys=no -o BatchMode=yes -o ConnectTimeout=8 node0 'sudo -n python3 -B -' \
  < docs/m1/evidence/s1-resource-budget-20261231/collect.py > /tmp/s1-resource-audit.json
# supplement.py uses the same transport and a separate output.
(cd docs/m1/evidence/s1-resource-budget-20261231 && sha256sum -c SHA256SUMS)
python3 -B docs/m1/evidence/s1-resource-budget-20261231/verify.py
python3 -B -m unittest discover -s tests/data -p test_s1_resource_budget.py -v
POSTGRES_PASSWORD=offline-validation ETL_DB_PASSWORD=offline-validation \
  docker compose --env-file /dev/null -f data/compose.s1.yml --profile etl config --quiet
```

Local validation: **249 M2 tests** completed (10 optional database tests
skipped), including eight new resource/contract/evidence regressions; **36 CD
tests** completed (one optional-jsonschema dependency skip). Complete Compose model,
checksum/arithmetic verification, documentation links and `git diff --check`
pass. CI is reported separately with the PR. This evidence does not establish
deployed quotas, full storage isolation or closure of Issue #3.
