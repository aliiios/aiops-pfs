
# M2 — Ground Truth and Versioned ML Datasets

## 1. Objective

The M2 dataset pipeline transforms PostgreSQL feature windows and
experimental run metadata into reproducible, versioned ML datasets
for M3.

The pipeline guarantees chronological splitting, explicit ground truth,
configuration provenance, exclusion auditing and SHA-256 integrity checks.

Related issue: #13.

## 2. Architecture

| Node | Role |
| --- | --- |
| node0 / S1 | Central PostgreSQL, ETL and dataset generation |
| node1 / S2 | ML training and inference (M3) |
| node2 / S3 | Lab application and experimental workloads (M1) |

Experimental metadata is produced on node2 and imported into PostgreSQL
on node0.

Metrics are collected by Prometheus and transformed by the ETL into
60-second feature windows.

The dataset is generated on node0 and transferred securely to node1.

## 3. Pipeline components

| Module | Responsibility |
| --- | --- |
| run_importer.py | Parse and validate experimental run metadata |
| run_repository.py | Transactional and idempotent run persistence |
| import_runs.py | Run import CLI |
| window_labeler.py | Whole-run and phase-aware ground truth |
| dataset_reader.py | Consistent PostgreSQL snapshot |
| dataset_splitter.py | Chronological run-level splitting |
| dataset_exporter.py | Immutable dataset publication and integrity checks |
| build_dataset.py | Dataset construction CLI |

## 4. Experimental run metadata

Run metadata is stored in the PostgreSQL table
`public.experiment_runs`.

The main fields are:

- run_id
- target_id
- scenario
- start_utc
- end_utc
- expected_symptoms
- status
- config_hash

The importer consumes:

- run.started.ndjson
- run.finished.ndjson

Run status mapping:

| Source status | PostgreSQL status |
| --- | --- |
| running | running |
| completed | done |
| failed_or_interrupted | aborted |

A completed run must have exit code 0.

An interrupted run may have a null exit code when the original
exit code could not be recovered.

Repeated imports are idempotent. Existing run identities and known
configuration hashes are protected against conflicting updates.

Unknown configuration hashes may be enriched using verified
historical evidence.

Original experiment metadata must be preserved.

## 5. Ground-truth approval contract

Approval documents are stored under:

    data/catalog/approvals/

Version 1 supports whole-run labels.

Version 2 additionally supports experimental phases.

Every approved run requires:

- A valid run UUID.
- A completed experimental run.
- An external evidence reference.
- A configuration hash matching PostgreSQL.
- Explicit configuration verification for eligible ground truth.

Unknown or unverified configuration provenance produces provisional
ground truth, which is excluded from ML datasets.

Labels must be derived from experimental evidence, not from the
features that the model will later consume.

## 6. Feature window eligibility

All timestamps use UTC.

Each feature represents a 60-second interval:

    (window_end - 60 seconds, window_end]

A window is eligible only when:

- Its quality is valid.
- It belongs to exactly one completed run.
- It is entirely covered by the run.
- Ground truth has been approved.
- Configuration provenance has been verified.
- Its experimental phase, if applicable, allows ML evaluation.

Windows with partial or missing quality, overlapping runs,
unverified metadata or incomplete run coverage are excluded.

## 7. Phase-aware ground truth

| Phase | Label | ML usage |
| --- | --- | --- |
| baseline | normal | Validation or test |
| fault | anomaly | Validation or test |
| recovery | NULL | Exclusion audit |
| transition | NULL | Exclusion audit |

For a phased run, a window must be entirely contained inside a
single phase to receive a binary label.

Recovery and transition windows retain their experimental
context in the exclusion audit.

Traditional healthy runs remain compatible with whole-run labeling.

## 8. Leakage prevention

Datasets are split chronologically by complete experimental run.

A run must never appear in more than one partition.

Training contains only confirmed healthy windows from
non-phased runs.

Phased experimental runs are reserved for validation or test.

The temporal embargo is defined as:

    embargo_s = history_s + forecast_horizon_s

Runs crossing a partition boundary or embargo are excluded rather
than divided.

Features and ground truth are exported into separate CSV files.

The following ground-truth fields must never be used as model inputs:

- label
- phase
- run_id
- evidence_ref
- partition

Excluded windows must not be treated as consecutive observations
by downstream time-series components.

## 9. Export format

A published dataset has the following layout:

    dataset-version/
        train/
            features.csv
            ground_truth.csv
        validation/
            features.csv
            ground_truth.csv
        test/
            features.csv
            ground_truth.csv
        phase_audit.csv
        manifest.json
        SHA256SUMS

The feature schema remains at version 1.

The manifest format is version 2.

CSV files use UTF-8 encoding. SQL NULL metric values are represented
by empty CSV fields, not zero.

The manifest records:

- Dataset version.
- Source Git commit.
- Snapshot timestamps and target IDs.
- Split policy and embargo.
- Run IDs and configuration hashes.
- Partition row counts.
- Label and phase distributions.
- Exclusion counts.
- File sizes and SHA-256 hashes.

The phase audit records every excluded feature window and its
exclusion reason.

Every source feature must be accounted for:

    source features
        = training rows
        + validation rows
        + test rows
        + excluded rows

Publication uses a temporary staging directory and a version lock.

Existing published dataset versions are never overwritten.

## 10. Initial CloudLab pilot dataset

Dataset version:

    cloudlab-lab-api-20261220-v1

Target:

    s3.lab-api

Approval file:

    data/catalog/approvals/cloudlab-20261220.json

### Selected experiments

| Run prefix | Scenario | Intended partition |
| --- | --- | --- |
| 91918a28 | healthy_variable | train |
| ac175b6f | healthy_variable | excluded by temporal boundaries |
| 3f24a63d | healthy_variable | validation |
| f218e4a8 | cpu_pressure | test |

The three completed healthy-variable runs were reconciled with
M1 using historical traffic-generation configuration from
PR #54, commit c1fc822f21b6a277947fee902061b4fb196a7806, and the corresponding k6 execution evidence.

Their configuration provenance is represented by a SHA-256 digest
of the agreed configuration-file checksum manifest.

The CPU experiment uses the retrospectively verified SHA-256
fingerprint of its saved configuration.

### CPU experiment phases

December 20, 2026 — UTC:

| Phase | Start | End |
| --- | --- | --- |
| baseline | 20:21:48 | 20:26:48 |
| fault | 20:26:48 | 20:31:49 |
| recovery | 20:31:49 | 20:36:49 |

M1 confirmed the CPU-pressure experiment using Prometheus
measurements and experimental execution evidence.

### Split parameters

| Parameter | Value |
| --- | --- |
| Snapshot start | 2026-12-20T17:45:00Z |
| Snapshot end | 2026-12-20T20:39:00Z |
| Training end | 2026-12-20T17:56:00Z |
| Validation end | 2026-12-20T19:56:00Z |
| Sampling interval | 60 seconds |
| History assumption | 360 seconds |
| Forecast horizon | 300 seconds |
| Embargo | 660 seconds |

The exact exported row counts and file hashes are recorded in the
published manifest. The initial expected distribution was 10 training,
59 validation and 8 test windows.

The manifest is the authoritative source for actual counts.

## 11. Reproduction on CloudLab

### Run import

Transfer a snapshot of the experimental NDJSON metadata from
node2 to a private directory on node0.

Run the importer with the configured PostgreSQL service account.

    python -m data.datasets.import_runs /runs

The command defaults to dry-run.

To persist validated metadata:

    python -m data.datasets.import_runs /runs --apply

Repeat the same import to verify idempotence.

### Dataset generation

The following commands assume that the M2 S1 deployment is running
and the PostgreSQL service-account environment is configured.

See the S1 deployment documentation for infrastructure prerequisites.

On node0:

    cd /srv/aiops/m2/project

    dc() {
        sudo docker compose \
          --env-file .env.m2.s1 \
          -f data/compose.s1.yml \
          "$@"
    }

Prepare the persistent output directory:

    DATASET_OUTPUT_ROOT=/srv/aiops/m2/datasets

    sudo install -d \
      -o "$(id -un)" \
      -g "$(id -gn)" \
      -m 700 \
      "$DATASET_OUTPUT_ROOT"

Define the build command:

    build_cloudlab_dataset() {
        dc --profile etl run \
          --rm \
          --no-deps \
          -T \
          --user "$(id -u):$(id -g)" \
          -v /srv/aiops/m2/project/data/datasets:/app/data/datasets:ro \
          -v /srv/aiops/m2/project/data/catalog/approvals:/approvals:ro \
          -v "$DATASET_OUTPUT_ROOT:/datasets:rw" \
          --entrypoint python \
          etl \
          -m data.datasets.build_dataset \
          --start 2026-12-20T17:45:00Z \
          --end 2026-12-20T20:39:00Z \
          --target s3.lab-api \
          --train-end 2026-12-20T17:56:00Z \
          --validation-end 2026-12-20T19:56:00Z \
          --history-s 360 \
          --forecast-horizon-s 300 \
          --approvals /approvals/cloudlab-20261220.json \
          "$@"
    }

Run the dry-run first:

    build_cloudlab_dataset

Check:

- All approvals are valid.
- No configuration hashes conflict.
- All three partitions are non-empty.
- Training contains only normal, non-phased windows.
- Recovery and transition windows are excluded.
- Feature accounting is complete.

To publish, use the full Git SHA corresponding to the deployed
pipeline and a new dataset version.

    SOURCE_REVISION=$(cat .m2-dataset-source-revision)

    DATASET_VERSION=cloudlab-lab-api-20261220-v1

    build_cloudlab_dataset \
      --publish \
      --output-root /datasets \
      --version "$DATASET_VERSION" \
      --source-revision "$SOURCE_REVISION"

Do not rerun publication using an existing dataset version.

## 12. Integrity verification

On node0:

    cd /srv/aiops/m2/datasets/cloudlab-lab-api-20261220-v1

    sha256sum -c SHA256SUMS

    python3 -m json.tool manifest.json

All eight checksum entries must pass.

Confirm that:

- Feature and ground-truth keys match.
- Exported keys are unique.
- Run IDs are disjoint across partitions.
- No ground-truth fields appear in features.csv.
- Exported and excluded keys are disjoint.
- Source feature accounting is complete.

## 13. Secure delivery to M3

The dataset was transferred from node0 to node1 using SSH through
the operator's workstation.

A temporary receiving directory was used on node1.

The dataset checksums and the SHA-256 fingerprint of SHA256SUMS
were verified before the final directory was published.

Final location on node0:

    /srv/aiops/m2/datasets/cloudlab-lab-api-20261220-v1/

Final location on node1:

    /home/rssp/.local/share/aiops/m2-datasets/cloudlab-lab-api-20261220-v1/

The recipient can independently verify the dataset:

    cd "$HOME/.local/share/aiops/m2-datasets/cloudlab-lab-api-20261220-v1"

    sha256sum -c SHA256SUMS

No additional network ports or public dataset hosting are required.

Raw datasets and credentials must not be committed to GitHub.

## 14. Tests

From the repository root:

    source data/etl/.venv/bin/activate

    python -m unittest discover \
      -s tests/data \
      -p "test_*.py" \
      -v

The test suite covers:

- Run metadata validation.
- PostgreSQL run persistence and idempotence.
- Configuration provenance.
- Window and phase boundary validation.
- Feature quality filtering.
- Chronological splitting.
- Embargo enforcement.
- Cross-partition leakage prevention.
- CSV and manifest generation.
- Exclusion audit accounting.
- SHA-256 verification.
- Immutable version publication.
- Approval versions 1 and 2.
- Dry-run and publication CLI behaviour.

Database integration tests require their configured PostgreSQL
test environment.

## 15. CloudLab validation

The following integration steps were successfully performed:

- Experimental metadata reconciliation with M1.
- Run re-import and idempotence verification.
- Configuration hash enrichment.
- Dataset dry-run against real PostgreSQL data.
- Publication of the initial versioned dataset.
- SHA-256 and feature-accounting validation.
- Secure transfer to node1.
- Independent integrity verification on node1.
- Dataset handover to M3.

## 16. Limitations and follow-up

The initial dataset is a pilot for end-to-end ML integration.

It is not large or diverse enough for reliable performance claims.

The dataset currently focuses on s3.lab-api and one CPU-pressure
experiment.

The temporal-history assumption must be confirmed against all M3
models before the final evaluation dataset is frozen.

Downstream ML components must respect gaps in the exported time
series and must not construct temporal sequences across excluded
windows or independent experimental runs.

The binary ground truth describes anomaly states. Future-horizon
evaluation must use an explicitly defined forecast-target policy.

Further work:

- Collect additional healthy and failure experiments.
- Extend the dataset to host targets with separate verified evidence.
- Confirm model-specific history and forecast requirements.
- Produce and freeze the final J10 evaluation dataset.
- Validate the complete ML evaluation pipeline with M3.

Every new dataset publication must use a new immutable version.


### Deployed source revision verification

Dataset publication must use source files exported from a specific
committed Git revision.

The source revision and SHA-256 manifest are generated on the trusted
workstation from the Git archive, not from potentially modified
working-tree files.

On the workstation:

```bash
(
    set -euo pipefail

    REVISION=$(git rev-parse HEAD)

    DEPLOY_DIR=$(mktemp -d)

    trap 'rm -rf -- "$DEPLOY_DIR"' EXIT

    git archive "$REVISION" \
      data/datasets \
      data/catalog/approvals \
      | tar -xf - -C "$DEPLOY_DIR"

    cd "$DEPLOY_DIR"

    printf '%s\n' "$REVISION" \
      > .m2-dataset-source-revision

    {
        find data/datasets \
          -type f -name '*.py'

        find data/catalog/approvals \
          -type f -name '*.json'

        printf '%s\n' .m2-dataset-source-revision
    } | LC_ALL=C sort \
      | xargs sha256sum \
      > .m2-dataset-source-SHA256SUMS

    tar -cf - \
      data/datasets \
      data/catalog/approvals \
      .m2-dataset-source-revision \
      .m2-dataset-source-SHA256SUMS \
      | ssh node-0 \
        'tar -xf - -C /srv/aiops/m2/project'
)
```

Deployment must be performed while no dataset publication is active.

On node0, before publishing a dataset:

```bash
(
    set -euo pipefail

    cd /srv/aiops/m2/project

    sha256sum --check --strict \
      .m2-dataset-source-SHA256SUMS

    diff \
      <(
        find data/datasets \
          -type f -name '*.py' \
          | LC_ALL=C sort
      ) \
      <(
        awk '{print $2}' \
          .m2-dataset-source-SHA256SUMS \
          | grep '^data/datasets/.*\.py$' \
          | LC_ALL=C sort
      )

    test -z "$(
        find data/datasets \
          -type l -name '*.py' -print
    )"

    SOURCE_REVISION=$(cat .m2-dataset-source-revision)

    [[ "$SOURCE_REVISION" =~ ^[0-9a-f]{40}$ ]]

    echo "PASS: Deployed dataset source verified"

    echo "Source revision: $SOURCE_REVISION"
)
```

Publication must not proceed if verification fails.

This procedure verifies the deployed Python modules and approval
documents against the files exported from the selected Git revision.

The checksum manifest is produced on a trusted workstation and
transferred through authenticated SSH.

The initial pilot dataset predates this additional deployment
verification procedure. Its immutable published version is not
rewritten retrospectively.