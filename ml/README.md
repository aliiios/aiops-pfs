# AIOps ML

## Development environment

Python 3.12 and uv are required.

Execute the following commands from the repository root.

## Install dependencies

    uv sync --project ml --locked

## Run tests

    uv run --project ml --locked python -m pytest tests/ml -q

## Lint and format verification

    uv run --project ml --locked ruff check ml/src ml/train ml/eval tests/ml

    uv run --project ml --locked ruff format --check ml/src ml/train ml/eval tests/ml

## Reproduce synthetic Isolation Forest evaluation

    uv run --project ml --locked python -m ml.eval.compare_models

## Notes

- Run pytest using python -m pytest from the repository root.
- The synthetic ML models are provisional.
- CloudLab feature profiles and training data will be integrated separately.
- Model binary artifacts are not committed to Git.

## Inference worker

The worker consumes aggregated PostgreSQL features and writes
contract-compliant results to analysis_results.

### Runtime configuration

- AIOPS_ML_DSN: PostgreSQL connection string supplied securely
  through the environment.
- Use a login account assigned the aiops_ml permission role.
- Default schedule: every 60 seconds, at UTC minute +30 seconds.
- Default bounded replay: five windows, newest first.
- Default metrics endpoint: 127.0.0.1:9108/metrics.

Never commit database credentials.

To launch the provisional worker:

    uv run --project ml --locked python -m ml.src.main --provisional

To execute one scheduled tick:

    uv run --project ml --locked python -m ml.src.main \
      --provisional --once

To manually replay a historical UTC minute:

    uv run --project ml --locked python -m ml.src.main \
      --provisional --window-end 2026-12-19T18:00:00Z

The provisional runtime enables static thresholds, persistence
and linear disk forecasting. MAD and Isolation Forest inference
components are implemented and tested, but trained CloudLab
models must be registered before activation.

### SQL guarantees

- UTC-aligned one-minute windows.
- Data quality and schema validation.
- Missing or malformed input produces unknown decisions.
- Transactional processing.
- Deterministic UUID result identity.
- Idempotent upsert preserving existing identifiers.
- Valid results cannot be downgraded by incomplete replays.

Bounded replay is not unlimited recovery. Longer outages
require explicit historical replay or a future durable cursor.

### Monitoring

Continuous mode exposes Prometheus metrics:

| Metric | Meaning |
|---|---|
| aiops_ml_ticks_total | Worker ticks |
| aiops_ml_failed_ticks_total | Database-interrupted ticks |
| aiops_ml_windows_processed_total | Committed processing attempts |
| aiops_ml_results_generated_total | Generated results, including replay |
| aiops_ml_results_written_total | Actual inserts and updates |
| aiops_ml_last_processed_window_timestamp_seconds | Latest committed window |
| aiops_ml_freshness_seconds | Age of latest committed window |
| aiops_ml_latest_unknown_results | Unknown generated results in latest window |
| aiops_ml_latest_missing_windows | Missing target windows |

Freshness is calculated at scrape time. It is NaN before the
first successful window, and does not decrease simply because
an older historical window is replayed.

Worker freshness is not source-data health: missing windows
can be processed successfully. Consumers must inspect quality
metrics separately.

Prometheus endpoint availability alone is not readiness.
Do not expose the endpoint to the public network.

### Docker

Build from the repository root using the installed uv version:

    docker build \
      --build-arg UV_VERSION="$(uv --version | awk '{print $2}')" \
      -t aiops-ml:dev ml

The container runs as a non-root user and requires an explicit
runtime mode.

To run on the shared private application network, after the
database DSN and network have been provisioned:

    docker run --rm \
      --network aiops-network \
      --env AIOPS_ML_DSN \
      aiops-ml:dev \
      --provisional --metrics-host 0.0.0.0

The network name is an example and must be coordinated with M1.

### Integration verification

From the repository root:

    ./tests/ml/run_postgres_integration.sh

    ./tests/ml/run_worker_container_smoke.sh

The container smoke test uses a separate PostgreSQL instance,
temporary credentials, an isolated Docker network, and temporary
container resources. It validates SQL writes, idempotent replay,
metrics exposure and graceful shutdown.

### Remaining CloudLab work

- Real-data training and threshold calibration.
- Versioned MAD and Isolation Forest model activation.
- Shared Prometheus scrape configuration.
- M4 selection of operational detection and forecasting methods.
- Production deployment and real-data end-to-end validation.

### Operational decision conventions

- Static anomaly score = observed value - configured limit,
  expressed in percentage points.
- The static score threshold is 0.0.
- Same-quality replays may update corrected results while
  preserving their existing result identifiers.
- Incomplete replays cannot overwrite valid results.
- Consumers must account for late results and corrections.

Provisional M4 method priorities:

- Anomalies: isolation_forest > mad > static.
- Disk forecasting: linear > persistence.

Only available, valid results from enabled methods are eligible.
Final method selection depends on real-data evaluation.


## Versioned trained-model runtime

The worker supports two mutually exclusive runtime modes:

- `--provisional`: static thresholds and disk forecasting only.
- `--model-registry PATH`: static thresholds, disk forecasting,
  registered MAD baselines and Isolation Forest models.

The model registry uses schema version 1 and contains:

- `mad_models`: target, metric, model version, threshold,
  fitted center, MAD, sample count, status and dataset provenance.
- `isolation_forest_models`: profile, relative artifact path,
  relative manifest path and pinned `manifest_sha256`.

Both host and lab_api Isolation Forest profiles are required.
At least one usable MAD model must be registered.

The loader validates model status, dataset provenance, feature order,
artifact SHA-256, manifest SHA-256, fitted preprocessing,
fitted estimator and dependency compatibility.

Invalid model registries prevent worker startup. There is no silent
fallback to provisional mode.

Only trusted model directories and artifacts must be used.
Group- or world-writable registry and model paths are rejected.
Mount model directories read-only during deployment.

SHA-256 detects corruption and changes relative to trusted metadata;
it does not establish artifact authenticity independently.
Joblib deserialization can execute code, so never load untrusted artifacts.

MAD thresholds must be strictly positive. Isolation Forest thresholds
may be negative because the score convention is -decision_function.

Both profiles are mandatory for the final release.
Partial-profile deployment is outside the current release scope.
A cloudlab_validated status is a release declaration, not independent
proof of scientific model performance.

The final CloudLab deployment requires models trained and evaluated
on the approved real datasets.
