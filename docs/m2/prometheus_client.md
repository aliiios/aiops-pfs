# Prometheus Client — M2

## Objective

The Prometheus client retrieves standardized monitoring
metrics from the Prometheus HTTP API.

It is the data extraction component of the M2 ETL pipeline.

## Architecture

Prometheus on node0
    -> HTTP query_range
    -> Python Prometheus client
    -> ETL normalization
    -> PostgreSQL

## Configuration

- API endpoint: /api/v1/query_range
- Scrape interval: 15 seconds
- Aggregation window: 60 seconds
- Query step: 60 seconds
- Grace period: 15 seconds
- Timezone: UTC
- HTTP socket timeout: 10 seconds
- Prometheus evaluation timeout: 5 seconds
- Maximum attempts: 3
- Retry backoff: 1 and 2 seconds

## Data handling

- Missing values are never replaced with zero.
- NaN and infinity are converted to None.
- Duplicate series and timestamps are rejected.
- Invalid JSON and API errors raise explicit exceptions.
- Only closed, minute-aligned windows are requested.

## Aggregation

Average aggregation is used for standard metrics.

Availability uses minimum aggregation.

Sample counts are retrieved with count_over_time.

The ETL must validate usable samples before assigning
a final window quality.

## Local tests

    python3 -m unittest discover \
      -s tests/data \
      -p 'test_prometheus*.py' -v

## CloudLab connection

Prometheus is accessible through an SSH tunnel:

    ssh -o ExitOnForwardFailure=yes -N \
      -L 127.0.0.1:19090:127.0.0.1:9090 node-0

The node-0 alias must be configured in the local SSH config.

Verify connectivity:

    curl -fsS http://127.0.0.1:19090/-/ready

## Live smoke test

    python3 -m data.etl.smoke_prometheus \
      --url http://127.0.0.1:19090

## Validation

- 18 unit tests passed.
- Four real CPU targets retrieved successfully.
- 20 CPU windows retrieved.
- Four source samples reported per CPU window.
- Live smoke test completed for all ten standardized metrics.

## Limitations

This component does not persist data in PostgreSQL.

Metric normalization, final quality calculation,
transactional upserts and watermark management belong
to issue #12.
