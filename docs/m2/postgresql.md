# AIOps PostgreSQL — M2

## Overview

PostgreSQL stores aggregated metrics, ML analysis results,
experimental runs, incidents, notifications and ETL checkpoints.

The production database will be hosted on node0 (S1).
Local development uses PostgreSQL 17 through Docker Compose.

## Database schema

| Table | Responsibility |
|---|---|
| targets | Monitored target catalog |
| features | Aggregated 60-second metric windows |
| cursors | ETL checkpoints |
| experiment_runs | Experimental runs and ground truth |
| analysis_results | ML anomaly and forecast results |
| incidents | Incident lifecycle |
| notifications | Deduplicated notification receipts |

## Migrations

- 001_initial_schema.sql
- 002_analysis_and_incidents.sql
- 003_roles_and_permissions.sql
- 004_views.sql

Apply migrations in numerical order to a fresh database.

## Roles

- aiops_migrate: schema ownership and migrations
- aiops_ingest: targets, features, runs and checkpoints
- aiops_ml: read features and write ML results
- aiops_api: read monitoring data and manage incidents
- aiops_grafana: read-only monitoring views

These are NOLOGIN permission roles.
Application login accounts must be provisioned separately.

No application should connect using the administrator account.

## SQL views

- v_target_health: latest metrics and data freshness
- v_results: ML analysis results
- v_incidents: incident information

The provisional freshness threshold is 120 seconds.
Freshness and data quality are not equivalent to health.

## Data contract

- Aggregation interval: 60 seconds
- Timestamps: UTC
- Expected samples: 4
- Minimum usable samples: 3 per required metric
- Missing measurements: SQL NULL
- Feature primary key: target_id, window_end
- Quality: valid, partial or missing

The source metric catalog is contracts/metric.yml.

## Target initialization

Apply data/catalog/seed_targets.sql after migrations.

The initial catalog contains:

- s1.host
- s2.host
- s3.host
- s3.lab-api

The seed operation can be replayed without duplicates.

## Automated SQL tests

Configure an ignored local .env.m2.local file with the
PostgreSQL credentials required by data/compose.dev.yml.

Run:

    git fetch origin
    ./tests/data/run_schema_smoke.sh

Until the ML input contract PR #42 is merged, use:

    SQL_FIXTURE_REF=origin/feat/m2-input-contract \
      ./tests/data/run_schema_smoke.sh

The smoke test creates an isolated temporary database,
applies all migrations, initializes the catalog and
validates M2 and M3 synthetic fixtures.

Forecast fixtures are mapped to s3.host for SQL integration
because the synthetic s3.lab-disk target is not registered.

Synthetic data is rolled back after testing.

## Security

- Never commit passwords or local environment files.
- No application superuser accounts.
- Grafana has read-only access to monitoring views.
- Use a separate database for destructive tests.

## Current limitations

- Production deployment is pending.
- Application login account provisioning is pending.
- Real Prometheus ingestion will be implemented separately.
- Automatic catalog synchronization is pending.
- The freshness threshold requires consumer validation.
