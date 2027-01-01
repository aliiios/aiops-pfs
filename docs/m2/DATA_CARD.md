# Data card — CloudLab AIOps dataset candidate

## Identification

- Version: `cloudlab-lab-api-20261227-candidate-v1`.
- Status: immutable candidate for M3 review; J10 evaluation freeze is pending.
- Producer node-0 path: `/srv/aiops/m2/datasets/cloudlab-lab-api-20261227-candidate-v1/`.
- Consumer node-1 path: `/home/rssp/.local/share/aiops/m2-datasets/cloudlab-lab-api-20261227-candidate-v1/`.
- Manifest SHA-256: `356711682ae6ac1c5bac8b56ea7ebc3be984ccacad43c1c9df2f38118f2d403d`.
- Producer implementation revision: `3981d9daae81bcdddf4ab720e5a2575c5c2d5e32`.

## Purpose and intended use

The candidate provides approved, time-windowed operational features and
separate ground-truth labels for the Niveau 1 anomaly detection prototype.
It is intended for M3 loader compatibility review and controlled baseline
training/evaluation. It is not a production monitoring corpus, and its current
pilot-sized test partition is not a definitive estimate of generalization.

## Collection and population

The snapshot targets `s3.lab-api` over UTC interval
`2026-12-20T17:45:00Z` through `2026-12-26T22:09:00Z`. It contains 8,904
source feature windows: 8,903 valid and one partial. Seventy-seven windows
are admitted by the existing external approval records: train 10, validation
59, test 8. The remaining 8,827 are recorded in the audit output with
exclusion reasons. The imported batch contains 145 completed and four aborted
runs; none is covered by the four existing training/evaluation approvals.

## Inputs, labels and splits

Feature columns follow the existing M2/M3 v1 contract and are stored separately
from ground truth. No labels are present in the model input feature CSV.
Splits are chronological and assigned by run, with a 660-second embargo;
run IDs are disjoint across train, validation and test. The present partitions
remain the previously approved pilot: train has 10 normal windows, validation
has 59 normal windows, and test has four normal baseline plus four anomaly
fault windows. These small counts are a major limitation.

No label is inferred from a scenario name, run status or symptom. New runs need
an external approval, evidence and matching config hash before they can enter a
partition. The validation-only run is excluded. At candidate-build time the
CF6C mapping was unresolved; M1 identified its UUID after publication. The
immutable candidate remains unchanged, while future M2 builds enforce its
exclusion and record the run metadata for audit.

## Quality and integrity

The builder validated non-empty partitions, temporal/run separation and the
configured embargo. Source-to-output accounting balances at 8,904 = 77
partitioned + 8,827 audited/excluded. The eight files listed by the immutable
manifest passed SHA-256 verification on node-0 and node-1. The current PR #68
loader accepted the node-1 copy. See
[`dataset-candidate-20261227.md`](dataset-candidate-20261227.md) for complete
aggregate counts and exclusions, and
[`dataset_data_dictionary.md`](dataset_data_dictionary.md) for fields,
units and null semantics.

## Known limitations and risks

- The candidate is concentrated on one service and retains a small pilot
  split; it must not be described as a representative final J10 dataset.
- Most source windows are excluded because verified ground truth is absent.
- New imports increase the experiment registry but currently contribute no
  approved ML samples.
- Post-publication clarification: M1 identified CF6C as run
  `88cf4ab0-130c-464b-80b0-e3dc54e69e1e`. This immutable candidate was not
  rebuilt or modified. M2 now excludes that run from every future ML split and
  records its run metadata in the new manifest/audit. The candidate remains
  integration-only and must not be treated as final training/evaluation data.
- Other runs and phases still require evidence-based M1/M3 approval before
  validation/test use.
- Feature health thresholds, broader service/scenario coverage and the final
  evaluation protocol remain to be measured or approved.
- The dataset contains operational telemetry; raw rows and source files remain
  on private CloudLab hosts and are not committed here.

## Change and access controls

Versions are immutable; a new build gets a new version directory and manifest.
M2 owns collection, ETL, schema, integrity and publication. M3 owns loader and
model consumption. M1 supplies experiment provenance and run approvals. Access
is through the private node-1 consumer path; no public distribution is
intended.

## Post-publication provenance for the final handoff

The [24-run import receipt](evidence/import-24-s1-20261228.json) records
the separate factual import on 2026-12-28 at 23:58 UTC. The pinned
inventory produced 24 inserts and zero conflicts; the replay reported
24 unchanged rows. The catalog of run approvals and this immutable
candidate were preserved. The imported cohort has no J10 partition
assignment or ML approval. The
[December 29 qualification handoff](reconciliation-j10-20261229.md)
records the pending cohort and remaining experimental coverage.

### Subsequent operational receipts

The [17-run receipt](evidence/import-17-s1-20261229.json) records the next
transaction. The [systemd receipt](evidence/ground-truth-first-import-20261230.json)
records eight further inserts and a replay with 232 unchanged UUIDs.
The [qualification matrix](evidence/matrice-j10-20261230.csv) lists catalog
membership and proposed partitions separately. The integration candidate uses
its original [version and manifest checksum](dataset-candidate-20261227.md).

The [separate lab_api development publication](evidence/development-v1/README.md)
has 945 train windows, 75 validation windows and an empty test partition.
The [S2 host import and replay receipt](evidence/import-s2-host-20270101.json)
records a factual import with no scientific partition assigned to the run.
