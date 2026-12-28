# Issue #5: canonical rules and operational signals

Repository baseline: `0be7f5f5ab1671727e44864e370054b7ee2bd853`.
This change completes local implementation and validation for
[issue #5](https://github.com/aliiios/aiops-pfs/issues/5), while deployment and
review remain outstanding. No production configuration was changed or reloaded.

## Acceptance criteria and preserved work

| Criterion | Implementation / evidence | State |
|---|---|---|
| v1 CPU/RAM/disk/network/errors/uptime and HTTP metrics | Existing seven host and five lab recording rules retained byte-for-byte; names, units, labels and profiles remain compatible with `contracts/metric.yml` | Implemented; live feature series observed |
| M2/M3 compatibility | New regression loads M2's catalogue, compares required profiles to M3 input validation and each producer rule set; operational names are disjoint from v1 features | Local checks passed; member review pending |
| Counter resets and absent targets | Real promtool fixtures exercise CPU/network/HTTP counter resets, exporter failures, discovery removal, real availability zero and zero-traffic error absence | Implemented and tested |
| Health/absent/lag | Seven operational recordings in `rules/health.yml`, 15-second evaluation | Implemented; not deployed |
| M4 incident integration | Existing scrape attribution, Alertmanager configuration and three canonical alerts preserved; tests cover affected-target attribution, source/API failures and legacy rollback | Implemented on main; not active in the observed live configuration |
| Quality evidence and review | Retained live snapshot and checksums, offline tests and CI; prior healthy-window evidence in PR #84 is reused | Review and deployment acceptance pending |

The feature contract is **not extended**. M2 continues to consume seven
host metrics and five lab metrics in closed UTC 60-second windows, with
four expected samples and at least three usable samples. M3 retains its
existing input profiles and model feature selection. Missing feature series
remain missing/NULL, never operational zeros. The existing `aiops:err_pct`
is absent when request rate is zero; an observed probe failure with a working
exporter yields real availability 0. Reset tests verify `rate` is applied to
counters before aggregation.

## Operational recording semantics

All seven new series have only `target_id`; they are diagnostic signals,
not inputs to `features`, training splits or metric v1 counts.

| Recording | Definition / units | Missing and failure semantics |
|---|---|---|
| `aiops:target_expected` | 1 for the four contract targets plus `s1.aiops-api` and `s1.etl` | Explicit reviewed inventory; update when target ownership changes |
| `aiops:target_health` | Scrape `up` by target from node/app/aiops-api/etl jobs | 0 for a failed configured scrape; absent after discovery disappears/stales. It measures scrape transport, not application health |
| `aiops:target_absent` | 1 when an expected target lacks a health series, otherwise 0 | Keeps missing discovery distinct from `up=0`; never fills feature metrics |
| `aiops:etl_dependencies_healthy` | 1 if both exporter dependency gauges are known/up, 0 if a known dependency is down | Unknown `-1` or failed ETL scrape removes the result; does not duplicate `/health`'s latest-cycle outcome check |
| `aiops:etl_lag_s` | Exporter's latest closed window minus committed checkpoint, seconds | Filters unknown `-1`; legitimate zero backlog retained; suppressed if ETL scrape fails |
| `aiops:etl_cursor_age_s` | Exporter's age of committed checkpoint, seconds | Filters unknown `-1`; evaluate alongside stale and dependency health |
| `aiops:etl_stale` | Exporter stale flag, 0/1 | Suppressed on failed scrape; a missing flag is not a healthy zero |

Freshness and dependency status must be read together. A stale process can
continue exposing its last known lag; the stale flag is retained separately.
These recordings do not prove ingestion lag p95 ≤90 seconds: the exported
backlog gauge is not a distribution of per-window source-to-commit delays.
A single zero-backlog observation cannot satisfy that acceptance objective.

## Pending changes and deployment compatibility

PR #82 owns the ETL scrape job and its static `s1.etl` labels. This PR leaves
`prometheus.yml` unchanged and adds no duplicate job. Before that job is
activated, `s1.etl` will correctly report absent, while ETL operational
recordings have no samples. The API target similarly reports absent until
the main M4 monitoring integration is deployed.

The existing Ansible playbook already stages the full rule directory. Its
validation/recovery helper now recognizes the health group and checks its
exact rule names and health. An installed snapshot determines whether that
group and the optional ETL scrape must be present. Legacy snapshots without
health.yml remain restorable; rollback removes only that known optional file
and preserves prior M4 rules. Unrecognized rule file drift still blocks an
update. ETL scrape checks support PR #82's later activation and retirement
during rollback; they still require fresh samples while ETL is configured.

M2 review follow-up: configured `etl:9108` must be present, UP and have no
scrape error, even if it was absent from both healthy-scrape snapshots. Each
activation/restore requires its successful `lastScrape` to be strictly later
than the verified successful reload timestamp, no older than 60 seconds and
not in the future. First startup applies the same mandatory gate using the
startup boundary; DOWN/missing ETL fails instead of emitting the optional M4
bootstrap warning. An unchanged configuration still requires a recent
successful ETL scrape. Automatic rollback and `prometheus_restore` derive the
requirement from the restored configuration, so legacy snapshots without ETL
remain recoverable without that target. These checks do not prove ETL
ingestion health or lag acceptance.

Both complete candidate configurations were checked: main plus the new rules,
and the same rule layout with PR #82's pending scrape configuration. Both
load 7 host, 5 lab, 7 operational recordings and all 3 M4 alerts. No pending
PR was merged into this branch.

## Read-only live evidence

[Evidence snapshot](evidence/issue5-20261228/live.json), collected on node0
at **2026-12-28 00:42:39.948672 UTC**, reports:

- Seven host and five lab rules healthy, with 26 canonical series (7 × 3
  hosts plus 5 lab metrics), one series per metric/target.
- All ten configured scrape targets UP. Only host/lab recording groups are
  loaded; M4 alert rules and the API scrape are not loaded in this snapshot.
- No `up{job="etl"}`, new operational recordings or `aiops_source_up` samples.
- A direct GET from the existing Prometheus container to `etl:9108/metrics`
  succeeds. PostgreSQL/Prometheus dependencies report 1, cursor freshness
  approximately 40.1 seconds, ingestion backlog 0 and stale flag 0.

This is a point-in-time reachability/series check, not a coverage or lag-p95
study. Existing healthy-window coverage evidence in
`docs/m1/healthy-run-scrape-coverage-20261227.md` (PR #84) is retained without
repeating its audit. Its recording-rule coverage does not establish exporter
scrape availability or activation of rules added here.

## Validation and reproduction

Promtool v3.17.0 passes 13 deterministic scenarios: feature normalization,
counter resets, absent/down targets, zero traffic, real outage zero,
ETL dependency/unknown/lag/stale states and all three M4 alerts. CI now runs
these fixtures after checking the complete deployed rule layout.

```sh
docker run --rm --network=none --entrypoint /bin/promtool \
  --mount "type=bind,src=$PWD,dst=/workspace,readonly" --workdir /workspace \
  prom/prometheus:v3.17.0 test rules tests/prometheus/rules.test.yml
python3 -B -m unittest discover -s tests/infra -v
python3 -B -m unittest discover -s tests/data -p test_recording_contract.py -v
```

Regression scope includes upgrade failure/automatic rollback, explicit legacy
restore, health-group runtime validation and optional ETL target activation/
retirement. Local suites ran 40 infrastructure tests, 241 ETL tests (10
PostgreSQL integration cases skipped), 24 lab tests and 15 CD tests successfully.
The M2 activation review adds seven deployment regression tests (47 deployment
tests total), covering first ETL activation and startup, DOWN/missing targets,
pre-reload/invalid/stale timestamps, unchanged configuration and automatic
rollback to a baseline without ETL while retaining M4 rules. All 47 also pass
in a disposable checkout with PR #82's actual scrape configuration and test
patch applied. The synchronized full infrastructure suite runs 59 tests
successfully (one root-only service-context test skipped locally); both M2/M3
contract tests, Ansible syntax and complete promtool configurations pass.
Review validation uses main `d11600d` and PR #82 head `e63518c`; no live reload
is performed.
Evidence `SHA256SUMS` covers the live JSON and source fingerprint manifest;
the latter identifies unchanged producer/contract/M4 inputs and new health
rules. Run `sha256sum -c SHA256SUMS` in the evidence directory to verify.

## Remaining deployment-dependent acceptance

After separate deployment approval, use the existing reviewed Prometheus
deployment procedure. Verify all four rule files are discovered, all groups
report healthy evaluations, canonical labels/counts are preserved and M4
scrapes/Alertmanager delivery operate end to end. Verify ETL UP and fresh
operational samples after PR #82 is integrated. Confirm runtime behavior for
an authorized real error/outage without interpreting missing metrics as zero.
No live fault was induced for this PR. M2/M3 compatibility review and M4
notification evidence remain required before closing issue #5.
