# M2 — Dataset readiness audit

Date: 2026-12-27
Contributor: Andahmou-Mouatassime
Related issues: #13, #16

## Objective

Assess the availability and scientific readiness of the
CloudLab experiment inventory before the final J10 dataset freeze.

## Method

Read-only PostgreSQL queries executed on node-0 using
the existing ETL service account.

The connection was verified as read-only.

Approval documents were checked in origin/main and in
the deployed approval directory on node-0.

No production database writes, service restarts or dataset
publications were performed during this audit.

## Experiment inventory

| Target | Scenario | Completed runs |
|---|---|---:|
| s3.lab-api | healthy_variable | 146 |
| s3.lab-api | healthy_low_extended | 1 |
| s3.lab-api | cpu_pressure | 3 |
| s3.lab-api | ram_pressure | 1 |
| Total | | 151 |

Additional aborted runs: 5.

No network degradation, disk saturation, application interruption
or host-profile experimental runs were returned by this audit
of the imported PostgreSQL inventory.

This does not establish that such experiments were never executed
or that their metadata does not exist elsewhere.

## Ground-truth approval status

Approval document:

data/catalog/approvals/cloudlab-20261220.json

- Approval format: version 2.
- Registered approvals: 4.
- Configuration-verified approvals: 4.
- Completed runs without registered approval: 147.

## Existing dataset candidate

Version: cloudlab-lab-api-20261227-candidate-v1

| Partition | Feature windows |
|---|---:|
| Train | 10 |
| Validation | 59 |
| Test | 8 |
| Total | 77 |

Excluded and audited windows: 8827.

The candidate remains immutable and is intended for integration
testing only, not final scientific evaluation.

## Comparison with the M3 evaluation protocol

Reference: PR #70.

The final dataset requires verified ground truth, chronological
independent runs, healthy-only training and coverage of both
host and lab_api profiles.

Additional evidence, approvals and experimental coverage must
be coordinated before the final dataset is frozen.

CF6C remains excluded from future ML partitions according
to the implemented dataset policy.

## Conclusion

The M2 import, splitting, export and integrity-checking pipeline
is implemented.

The final J10 dataset is not yet scientifically ready.

Remaining work:

- Reconcile additional available experiment metadata.
- Verify configuration provenance and experimental evidence.
- Coordinate missing scenario coverage with the relevant owners.
- Agree chronological split boundaries with M3.
- Generate and validate a new immutable dataset version.
- Transfer the verified dataset to node-1.

No final dataset freeze is claimed by this audit.

## Read-only reconciliation with M1 evidence

[PR #79](https://github.com/aliiios/aiops-pfs/pull/79) at `b160bfb`
lists 174 unique completed run IDs. The proposed import is the exact
22 IDs marked `pending_import_review` in that revision, also listed in
the [read-only query](evidence/dataset-readonly-20261227.sql). S1 contained
none of those IDs at 19:58:23 UTC. The 124 declared artifact checksums for
the lot matched on S3. Startup config digests matched the files.
Twenty `healthy_variable` runs have recorded UTC start and end times.
Two `ram_pressure` runs have UTC phase timelines. CF6C is excluded and
was absent from S1. S2's immutable candidate passed all eight checksums.

M1 must provide stable staging with an exclusive writer. The owner must
authorize the proposed 22-run write. J10 further requires verified run
approvals, profile and scenario coverage including host and lab_api,
chronological split bounds and the lookback plus horizon embargo. Fit
preprocessing with healthy training data, tune on validation and freeze
the configuration before consulting the final test.

The S2 CSV audit confirmed one distinct run in each partition, no shared
run IDs, matching feature/ground-truth window keys, healthy-only train
rows and no label or run fields in the feature CSV. The observed gaps
between published window timestamps were 3,720 s and 1,680 s, both above
the 660 s manifest embargo. CF6C was absent from all three splits.

## Transaction S1 à 20:26 UTC

The authorized lot was imported from a private, fixed snapshot of the
same 22 IDs. All 124 declared source artifact hashes were rechecked,
and the 68 staged metadata file hashes were checked with the actual
M2 parser. The dry-run found zero existing IDs. The verified pre-import
backup was `aiops-20261227T200000Z-2170354`. The importer serialized
the preflight and the upsert with a table lock, reported 22 inserts and
zero updates, and verified 22 unchanged after commit. S1 now has 173
done, five aborted and no CF6C. The source files were preserved.
[Receipt](evidence/import-22-s1-20261227.json).

The four historical approvals remain the only catalog entries.
Importing the runs does not change training eligibility. The J10 freeze
awaits M1/M3 agreement on approvals, profile coverage and boundaries.
[Coordination on issue #13](https://github.com/aliiios/aiops-pfs/issues/13#issuecomment-8129711505).

## Qualification détaillée

La [matrice par run et la proposition de partitions](j10-qualification-20261227.md)
couvrent les 174 UUID du manifeste #79. Elles identifient les neuf UUID à
qualifier en priorité pour un sous-ensemble CPU/RAM lab_api et les lacunes
restantes pour le gel complet.
