
# M2 — Incremental ETL Pipeline

## 1. Overview

The AIOps ETL pipeline collects standardized metrics from
Prometheus, aggregates them into 60-second feature windows
and stores them in PostgreSQL.

The pipeline provides idempotent ingestion, transactional
checkpoint management and automatic recovery after outages.

## 2. Architecture

Prometheus
    |
    v
Prometheus Client
    |
    v
Extraction and Normalization
    |
    v
ETL Pipeline
    |
    v
PostgreSQL (features + cursors)
    |
    v
ML Inference and API Services

Production deployment is planned on node0 (S1).

## 3. Components

| File | Responsibility |
|---|---|
| catalog.py | Load and validate the metric catalog |
| prometheus_client.py | Retrieve Prometheus metrics |
| normalization.py | Validate and aggregate metric samples |
| extraction.py | Build feature batches |
| repository.py | PostgreSQL persistence and checkpoints |
| pipeline.py | Incremental ETL orchestration |
| main.py | CLI and continuous execution |

The metric catalog is defined in contracts/metric.yml.

## 4. Monitored targets

| Target ID | Hostname | Profile |
|---|---|---|
| s1.host | node0 | host |
| s2.host | node1 | host |
| s3.host | node2 | host |
| s3.lab-api | node2 | lab_api |

Ten standardized metrics are supported across two profiles.

## 5. Window aggregation

- Prometheus scrape interval: 15 seconds.
- Window duration: 60 seconds.
- Window step: 60 seconds.
- Timezone: UTC.
- Grace period: 15 seconds.
- Expected samples per metric: 4.
- Minimum samples per required metric: 3.

Each window represents the interval (window_end - 60s,
window_end].

Raw range-vector samples are retrieved through the
Prometheus instant query API to calculate usable sample
counts and aggregation values.

Aggregation methods are defined in the metric catalog.

## 6. Data quality

Each feature window has one of three quality levels:

| Quality | Definition |
|---|---|
| valid | Every required metric has enough usable samples |
| partial | Some usable samples exist, but coverage is insufficient |
| missing | No usable required metric samples exist |

Non-applicable metrics are stored as SQL NULL.

Missing or invalid samples are excluded from aggregation.

The counts JSONB field stores the number of usable samples
for each applicable metric, capped at the catalog's
``expected_samples`` value (4) to match the SQL/ML v1
contract. Every usable in-window sample still contributes
to aggregation. When timestamp jitter adds extra samples,
the ETL logs the target, metric, window, raw count and cap.

Data quality describes measurement completeness, not
whether a target is healthy.

## 7. PostgreSQL persistence

The features table uses the following composite primary key:

    (target_id, window_end)

The ETL uses INSERT ON CONFLICT DO UPDATE.

Identical replays do not modify existing rows.

Existing valid windows are protected against lower-quality
replays.

## 8. Checkpoint management

The cursors table stores the last committed window for
each ingestion source.

The default source is prometheus.

Features and checkpoints are written within the same
PostgreSQL transaction.

An advisory transaction lock prevents concurrent workers
from advancing the same checkpoint simultaneously.

The checkpoint advances only after successful persistence.

Any failed database transaction rolls back its changes.

## 9. Incremental execution

At first startup, the ETL processes the latest five
closed windows by default.

After restart, processing resumes from:

    checkpoint + 60 seconds

Each batch contains at most 60 consecutive windows.

When a backlog exists, the service processes subsequent
batches with a short delay.

When there are no new closed windows, no feature writes
are performed.

Historical recovery depends on Prometheus data retention.

## 10. Local development

Requirements:

- Python 3.12
- PostgreSQL 17
- Docker Compose
- Access to Prometheus

Install dependencies:

    python3 -m venv data/etl/.venv
    source data/etl/.venv/bin/activate
    pip install -r data/etl/requirements.txt

Apply the PostgreSQL migrations and seed the target catalog
according to docs/m2/postgresql.md.

For local development, start the SSH tunnel in a separate
terminal:

    ssh -o ExitOnForwardFailure=yes -N \
      -L 127.0.0.1:19090:127.0.0.1:9090 node-0

Configure the environment:

    export PROMETHEUS_URL=http://127.0.0.1:19090
    export PGHOST=127.0.0.1
    export PGPORT=15432
    export PGDATABASE=aiops
    export PGUSER=aiops_ingest_local

Supply PGPASSWORD securely at runtime.

Passwords must never be committed to the repository.

## 11. Execution

Single batch:

    python -m data.etl.main --once

Continuous execution:

    python -m data.etl.main --interval 60

Custom batch configuration:

    python -m data.etl.main \
      --bootstrap-windows 5 \
      --max-batch-windows 60 \
      --interval 60

Use Ctrl+C or SIGTERM to request service shutdown.

## 12. Logging

The service produces UTC timestamps and structured batch
statistics, including:

- Previous checkpoint.
- New checkpoint.
- Batch start and end.
- Extracted and affected rows.
- Quality distribution.
- Remaining closed windows.

The remaining_windows field measures the backlog relative
to the latest closed window identified during the cycle.

Events include:

- batch_committed
- no_new_windows

Temporary network and database connection failures are
retried in continuous mode.

Cycle success and failure records are emitted as one-line JSON. Failure
records contain a bounded component name and exception class only; raw exception
messages, connection strings and credentials are not logged.

## 13. Runtime health and Prometheus metrics

In continuous mode the ETL process serves an internal HTTP listener on
`0.0.0.0:9108` by default. It adds no host port mapping:

- `GET /health` returns HTTP 200 only after a successful recent ETL cycle,
  with both PostgreSQL and Prometheus last observed available and the cursor
  no older than the configured threshold. Startup, a failed latest cycle,
  either unavailable dependency, or stale cycle/cursor returns HTTP 503.
- `GET /metrics` returns Prometheus text exposition. Unknown timestamps are
  `-1` until observed; this is documented rather than represented as zero.
- Other paths return 404. The listener emits no per-request access logs.

The default stale threshold is 120 seconds. M1 can override the listener and
threshold with `ETL_METRICS_HOST`, `ETL_METRICS_PORT`, and
`ETL_STALE_AFTER_SECONDS`; matching CLI options are available. The ETL Compose
service exposes port 9108 only to its Docker networks, not to a host interface.
The current service joins M1's external monitoring network, so the proposed
Prometheus scrape target is `etl:9108` from that network. M1 must add the job
to the authoritative Prometheus configuration, select labels/interval and
reload it through M1's existing reviewed process. M2 does not change the
shared Prometheus service.

Illustrative scrape stanza for M1 review (merge into the existing config;
do not install it independently):

```yaml
scrape_configs:
  - job_name: aiops-etl
    static_configs:
      - targets: ["etl:9108"]
```

M1 must confirm that Prometheus shares the Compose monitoring network and
that its configuration/reload procedure accepts this target. The example
intentionally omits team-specific labels and interval policy.

Metrics include:

| Metric | Meaning |
|---|---|
| `aiops_etl_last_successful_cycle_timestamp_seconds` | Completion time of the last successful cycle, including a no-new-window cycle. |
| `aiops_etl_last_successful_ingestion_timestamp_seconds` | Completion time of the last cycle that extracted rows or advanced the cursor. |
| `aiops_etl_cycle_duration_seconds` | Process-local duration sum/count; `aiops_etl_cycle_duration_last_seconds` is the most recent duration. |
| `aiops_etl_rows_inserted_total`, `aiops_etl_rows_updated_total` | Process-local inserts and changed existing rows. Counts are measured transactionally before the upsert. |
| `aiops_etl_rows_affected_total`, `aiops_etl_rows_extracted_total` | Changed DB rows and extracted source rows, respectively. |
| `aiops_etl_errors_total{component=...}` | Failed cycles grouped by `postgres`, `prometheus` or `etl`; no run IDs or error strings. |
| `aiops_etl_postgresql_up`, `aiops_etl_prometheus_up` | Last observed availability; `-1` means not observed in this process. |
| `aiops_etl_prometheus_last_observed_timestamp_seconds` | Timestamp of the last successful or failed Prometheus request; idle cycles do not advance it. |
| `aiops_etl_ingestion_lag_seconds`, `aiops_etl_cursor_freshness_seconds`, `aiops_etl_stale` | Window lag, cursor age and stale state. |

A no-new-window cycle remains a successful ETL cycle and renews the cycle
health timestamp, but it performs no Prometheus request. It therefore preserves
the last dependency state (`up`, `down` or `unknown`) and does not renew the
Prometheus observation timestamp. A successful query-range request marks it
`up`; a Prometheus request failure marks it `down`.

`aiops_etl_prometheus_last_observed_timestamp_seconds` records the time of the
last successful or failed Prometheus request. Counters and timestamps are
process-local and reset after a container restart. Prometheus `up` independently
reports scrape reachability. Do not sum process counters across restarts
without applying counter-reset-aware PromQL.

## 14. Tests

Unit tests:

    python -m unittest discover \
      -s tests/data -p 'test_*.py' -v

Unit and PostgreSQL integration tests:

    M2_RUN_PG_INTEGRATION=1 \
    python -m unittest discover \
      -s tests/data -p 'test_*.py' -v

The integration test uses deterministic Prometheus data
and a real local PostgreSQL database.

Synthetic data is rolled back after testing.

Validation results:

- 62 unit tests passed.
- 1 PostgreSQL integration test passed.
- 63 tests passed in total.
- All ten standardized metrics queried successfully.
- Idempotent replay verified.
- Atomic rollback verified.
- Incremental checkpoint verified.

## 15. Real CloudLab recovery evidence

Date: 2026-12-20 (UTC).

A temporary Prometheus communication failure occurred
during continuous ETL execution.

Last committed checkpoint before failure:

    2026-12-20T04:27:00Z

The checkpoint remained unchanged during the failure.

After connectivity was restored, the ETL recovered:

- First recovered window: 04:28 UTC.
- Last recovered window: 04:33 UTC.
- Recovered windows: 6.
- Monitored targets: 4.
- Recovered feature rows: 24.
- Valid rows: 18 (75%).
- Partial rows: 6 (25%).
- Missing rows: 0.
- Remaining windows: 0.
- Exit code: 0.

The recovered batch covered every expected target and
window in the tested interval.

## 16. Issue #15 validation record (2026-12-27)

The observability implementation adds HTTP health and metrics, Compose health
checks, cursor freshness and lag, process-local cycle/row/error counters,
separate PostgreSQL/Prometheus availability, and structured redacted logs.
Local verification on the dedicated branch ran 209 data tests successfully;
10 PostgreSQL integration tests were skipped by the local configuration. The
ETL Docker image built and its CLI help smoke check included the new listener
options. Compose configuration validation passed using disposable placeholder
values. No CloudLab service or shared Prometheus scrape configuration was
changed. The issue #15 PR CI and M1 scrape review remain the deployment gates.

No manual checkpoint adjustment was required.

## 15. Known limitations

- Deployment on node0 remains to be completed.
- Docker packaging and health endpoints are tracked
  separately in issue #15.
- Historical recovery is limited by Prometheus retention.
- Previously committed partial or missing windows are
  not automatically reconciled by incremental execution.
- Dataset generation is tracked in issue #13.
- The root cause of the observed temporary network
  failure was not established.

## 16. Ownership

Component: M2 — Data Engineering.

Related issues: #10, #11, #12, #13, #15.

Downstream consumers:

- M3: ML training and inference.
- M4: API, incidents and monitoring dashboards.

## UTC-aligned scheduling

The production ETL is scheduled at second 18 of each
UTC minute, after the 15-second Prometheus grace period.

The ML worker is scheduled at second 30 and the incident
worker at second 40.

The ETL compensates for processing duration to avoid
schedule drift and accelerates processing during backlog
recovery.

Fixed scheduling does not guarantee downstream data
availability. Consumers must also handle late windows
and incomplete results.
