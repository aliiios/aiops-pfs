# M1 — Healthy `s3.lab-api` Prometheus coverage

Read-only evidence collected from node0 Prometheus on 2026-12-27. This report
checks the 161 healthy candidates in M2's qualification snapshot against the
95% raw-sample objective. It does not approve, import or relabel runs.

## Candidate identity and provenance

The candidate inventory is M2's read-only qualification snapshot at
`2026-12-27 20:39:33.075934+00`. It contains 161 `healthy_variable` runs for
`s3.lab-api` with profile `lab_api`, each with a UTC start/end interval and a
nonempty configuration hash. All 161 hashes match the PostgreSQL run hash in
that snapshot; each row records `startup_and_snapshot_match` provenance.
The inventory records a k6 summary for every candidate. It marks 141 as
imported and 20 as pending import review; none is approved by this evidence.
The M2 snapshot only has `run_interval_only` phase evidence for these healthy
runs, so this report does not claim separate phase boundaries.

Every candidate, its UUID, UTC interval, configuration and PostgreSQL hashes,
provenance fields, M2 window counts, and per-metric Prometheus counts are in
[the evidence CSV](evidence/healthy-run-scrape-coverage-20261227.csv). It has
161 unique UUID rows and covers 9,504 one-minute windows. The interval span is
`2026-12-20T22:37:57Z` through `2026-12-27T18:48:22Z`.

## Recording-rule sample coverage

The `lab_api` profile requires `cpu_pct`, `ram_pct`, `availability`,
`latency_ms` and `err_pct`. M1 records the corresponding `aiops:*` series at
15-second evaluation intervals. The Prometheus range query counted the
samples in each ETL one-minute window `(window_end - 60s, window_end]` at
minute-aligned UTC ends. Four samples per metric/window are expected. Coverage
caps a window's contribution at four samples, so excess samples cannot inflate
the percentage.

Equivalent per-metric PromQL expressions used with a 60-second query step:

```promql
count_over_time(aiops:cpu_pct{target_id="s3.lab-api"}[60s])
count_over_time(aiops:ram_pct{target_id="s3.lab-api"}[60s])
count_over_time(aiops:availability{target_id="s3.lab-api"}[60s])
count_over_time(aiops:latency_ms{target_id="s3.lab-api"}[60s])
count_over_time(aiops:err_pct{target_id="s3.lab-api"}[60s])
```

The query range covered `2026-12-20T22:00:00Z` through
`2026-12-27T19:00:00Z`; only the matrix's 9,504 candidate minute ends
contribute to these totals.

| Metric | Samples / expected | Coverage |
|---|---:|---:|
| `cpu_pct` | 37,999 / 38,016 | 99.9553% |
| `ram_pct` | 38,016 / 38,016 | 100% |
| `availability` | 38,016 / 38,016 | 100% |
| `latency_ms` | 38,016 / 38,016 | 100% |
| `err_pct` | 38,016 / 38,016 | 100% |
| **All five metrics** | **190,063 / 190,080** | **99.9911%** |

All 9,504 windows had at least three of four samples for every required
metric, meeting the ETL's per-window minimum as well as the 95% aggregate
objective. Every one of the 161 runs is at least 95% for each required metric;
the lowest per-run/per-metric value is 99.1525% (`cpu_pct`). The 17 short
samples are CPU recording-rule evaluations; they do not cause any window to
fall below three samples.

## Exporter scrape availability

Recording-rule samples and exporter scrape availability are distinct checks.
The `aiops:*` counts above measure the samples consumed by M2's ETL. The
following `up` checks count raw 15-second scrape observations for each source
job and sum `up` values to count successful scrapes. The one-minute windows
and expected denominator are the same (four scrapes per window).

```promql
count_over_time(up{job="app",target_id="s3.lab-api"}[60s])
sum_over_time(up{job="app",target_id="s3.lab-api"}[60s])
count_over_time(up{job="blackbox",target_id="s3.lab-api"}[60s])
sum_over_time(up{job="blackbox",target_id="s3.lab-api"}[60s])
count_over_time(up{job="cadvisor",host_id="s3"}[60s])
sum_over_time(up{job="cadvisor",host_id="s3"}[60s])
```

| Scrape job | Observed samples / expected | `up=1` samples / expected |
|---|---:|---:|
| `app` (`s3.lab-api`) | 38,016 / 38,016 | 38,016 / 38,016 |
| `blackbox` (`s3.lab-api`) | 38,016 / 38,016 | 38,016 / 38,016 |
| `cadvisor` (`host_id=s3`) | 38,016 / 38,016 | 38,016 / 38,016 |

All three scrape jobs had all four samples and `up=1` in every candidate
minute. This verifies scrape availability for the sources; it is not a
substitute for the required-metric recording-rule counts above.

## Reproduction and integrity

On node0, the range queries were executed through the Prometheus container
with `/bin/promtool query range`, `--step=60s`, and the UTC bounds shown
above. The equivalent command form is:

```sh
sudo docker exec aiops-s1-prometheus-1 /bin/promtool query range \
  --start=2026-12-20T22:00:00Z --end=2026-12-27T19:00:00Z --step=60s \
  http://127.0.0.1:9090 '<PromQL expression above>'
```

The candidate identities and hashes come from the M2 qualification snapshot,
not a new PostgreSQL query in this M1 audit. Its CSV SHA-256 is
`31a9ef62dc53ce30ec26f8c1f970f66161af1e22951eae92ad87ab8c201ce254`; the
qualification document SHA-256 is
`9db3e69c08df022e90af4e095065e57f4d5767f984af7257497d23d2f2cb322b`. The
versioned per-run evidence CSV SHA-256 is
`b012705e00f60f81adf05a51e406af283e46799ca9e5c96b2c8eb8d660db03dd`.
