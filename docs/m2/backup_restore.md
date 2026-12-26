# PostgreSQL Backup, Retention and Disaster Recovery

## 1. Objective

This document describes the backup and recovery architecture
implemented by M2 for the AIOps Level 1 project.

The solution covers:

- Consistent PostgreSQL logical backups.
- Backup integrity verification using SHA-256.
- Encrypted replication from S1 to S2.
- Encrypted off-CloudLab copies.
- Automated backup retention.
- Isolated PostgreSQL restoration.
- RPO and RTO measurement.
- Disposable filesystem and database failure scenarios.

Related issue: #14.

## 2. Recovery objectives

| Indicator | Target |
|-----------|--------|
| Recovery Point Objective (RPO) | <= 3600 seconds |
| Recovery Time Objective (RTO) | <= 900 seconds |
| Backup frequency | 30 minutes |
| S1 retention period | 7 days |
| Minimum retained S1 backups | 48 |

RPO represents the age of the recovered database snapshot at
the simulated failure time.

RTO represents the elapsed time between the start of the
recovery simulation and successful database validation.

The measured RTO covers the isolated PostgreSQL recovery
procedure, not the reconstruction of the entire CloudLab
infrastructure.

## 3. Infrastructure

| Component | Host | Responsibility |
|-----------|------|----------------|
| PostgreSQL | S1 / node0 | Central database |
| ETL | S1 / node0 | Continuous feature ingestion |
| Backup service | S1 / node0 | Consistent logical backups |
| Backup replication | S1 / node0 | Encryption and S2 transfer |
| Backup replica | S2 / node1 | Encrypted backup storage |
| Offsite replica | Personal workstation | Encrypted external storage |
| Restore environment | Personal workstation | Disposable PostgreSQL |
| Failure scenarios | Local workstation and S3 / node2 | Isolated resilience tests |

### Backup storage locations

- S1: `/srv/aiops/m2/backups/`
- S1 encrypted cache: `/srv/aiops/m2/backups/.encrypted/`
- S2: `/srv/aiops/m2-backups/`
- Workstation: `~/.local/share/aiops/m2-backups/`

### Data flow

```mermaid
flowchart TD
    PG["PostgreSQL - S1"] --> DUMP["Consistent pg_dump"]
    DUMP --> VERIFY["Manifest and SHA-256"]
    VERIFY --> S1["Protected local backup"]
    S1 --> ENC["GPG encryption"]
    ENC --> S2["Encrypted replica - S2"]
    S2 --> PC["Encrypted off-CloudLab replica"]
    S2 --> RESTORE["Isolated PostgreSQL restoration"]
    S1 --> RETENTION["Verified retention"]
    S2 --> RETENTION
    PC --> RETENTION
```

## 4. Implementation

| Script | Purpose |
|--------|---------|
| `data/backup/backup_postgres.sh` | Create a consistent PostgreSQL backup |
| `data/backup/verify_backup.sh` | Validate archive integrity and metadata |
| `data/backup/replicate_backup.sh` | Manual encrypted replication workflow |
| `data/backup/push_backup_s2.sh` | Autonomous encrypted S1-to-S2 replication |
| `data/backup/receive_encrypted_backup.sh` | Restricted S2 backup receiver |
| `data/backup/pull_backup_offsite.sh` | Retrieve encrypted replicas from S2 |
| `data/backup/restore_postgres.sh` | Isolated restoration and recovery validation |
| `data/backup/retention.sh` | Evaluate and apply S1 retention |
| `data/backup/retention_offsite.sh` | Coordinate replica-aware retention |

## 5. Consistent PostgreSQL backups

The backup service creates a PostgreSQL custom-format logical archive.

A repeatable-read snapshot is exported and shared with pg_dump
to ensure that database contents, table counts and cursor
metadata refer to the same consistent database state.

Global PostgreSQL objects are exported separately using
pg_dumpall.

Role password hashes are explicitly excluded.

Global objects are not part of the database snapshot and
must therefore not be assumed to share its exact timestamp.

### Backup directory structure

```text
aiops-YYYYMMDDTHHMMSSZ-PID/
├── database.dump
├── database.toc
├── globals.sql
├── manifest.json
└── SHA256SUMS
```

The manifest records:

- Backup identifier.
- Source environment.
- PostgreSQL version.
- Snapshot timestamp in UTC.
- Backup duration.
- Database archive metadata.
- Table row counts.
- Committed ETL watermarks.
- Snapshot consistency information.
- Password exclusion policy.

Backups are published only after successful archive creation,
validation and checksum generation.

Temporary files and partially created backups must not be
treated as published recovery points.

Backup directories and files use restricted filesystem
permissions.

A lock prevents overlapping backup executions.

### Manual backup

On S1:

```bash
cd /srv/aiops/m2/project

BACKUP_DIR=$(./data/backup/backup_postgres.sh)

echo "$BACKUP_DIR"
```

### Backup verification

```bash
./data/backup/verify_backup.sh "$BACKUP_DIR"
```

Independent checksum verification:

```bash
(
    cd "$BACKUP_DIR" &&
    sha256sum --check SHA256SUMS
)
```

Expected result:

```text
ALL BACKUP VERIFICATIONS PASSED
```

A corrupted copy of an archive was deliberately tested in
an isolated temporary directory and correctly rejected.

No production backup was modified during this test.

## 6. Encrypted replication

Backups are encrypted using GPG public-key encryption before
being transferred outside the S1 backup directory.

The GPG private key is not required on S1 or S2.

The encrypted replica contains:

```text
backup.tar.gpg
recipient.fingerprint
SHA256SUMS
```

The same ciphertext is reused for autonomous S2 replication
and the off-CloudLab copy.

This allows an exact SHA-256 comparison of all encrypted copies.

### S1 to S2

The S1 replication service uses a dedicated SSH key.

The S2 receiver is restricted to the backup-receiving command.

The receiver verifies:

- Backup identifier.
- Recipient fingerprint metadata.
- Encrypted archive checksum.
- Existing replica consistency.

The receiver publishes a backup only after successful validation.

A successful transfer produces an acknowledgement containing
the backup identifier and encrypted archive checksum.

### Manual replication of an existing backup

On S1:

```bash
cd /srv/aiops/m2/project

./data/backup/push_backup_s2.sh "$BACKUP_ID"
```

### Off-CloudLab replication

On the personal workstation:

```bash
cd ~/Projects/aiops-pfs

./data/backup/pull_backup_offsite.sh "$BACKUP_ID"
```

The encrypted archive is retrieved from S2 and verified
before being published to the workstation backup directory.

Identical replicas can be replayed without creating duplicate
or conflicting archives.

For backups already processed by autonomous replication, use
the existing encrypted copy rather than encrypting the same
database archive again.

GPG encryption may generate different ciphertext even when
the original plaintext is identical.

## 7. Scheduling

The following systemd timers automate backup management.

| Timer | Host | Schedule (UTC) |
|-------|------|----------------|
| `aiops-m2-backup.timer` | S1 | Every 30 minutes |
| `aiops-m2-replication.timer` | S1 | Every 5 minutes |
| `aiops-m2-offsite.timer` | Workstation | Every 10 minutes |
| `aiops-m2-retention.timer` | Workstation | Daily at 03:23 |

S1 systemd units are maintained in:

```text
data/deploy/s1/
```

Workstation user units are maintained in:

```text
data/deploy/workstation/
```

### S1 timer verification

```bash
systemctl list-timers --all 'aiops-m2-*'

systemctl is-active aiops-m2-backup.timer

systemctl is-active aiops-m2-replication.timer
```

### Workstation timer verification

```bash
systemctl --user list-timers --all 'aiops-m2-*'

systemctl --user is-active aiops-m2-offsite.timer

systemctl --user is-active aiops-m2-retention.timer
```

### SSH agent configuration

The workstation services require access to the configured
SSH identities and trusted host keys.

When necessary, the SSH agent environment can be imported
into the user systemd manager:

```bash
systemctl --user import-environment SSH_AUTH_SOCK
```

Connectivity can be checked using:

```bash
ssh -o BatchMode=yes node-0 hostname

ssh -o BatchMode=yes node-1 hostname
```

The S1 backup and replication timers operate independently
of the workstation.

Offsite replication and retention require the workstation
to be available and its SSH authentication to be operational.

The scheduled replication workflows select the latest backup.
Intermediate backups missed during an outage may require
explicit replication.

## 8. Backup retention

The retention policy applies to published S1 backups.

Parameters:

- Retention period: 7 days.
- Minimum retained backups: 48.
- Unreplicated backups: retained.
- Invalid or corrupted backups: not automatically deleted.
- S2 and offsite replicas: retained during the PFS project.

A backup is considered eligible for deletion only when:

1. It exceeds the retention age.
2. Removing it preserves the minimum retained backup count.
3. The original backup passes integrity verification.
4. Its encrypted cache passes integrity verification.
5. A valid S2 replication receipt exists.
6. The S2 and workstation copies are verified.
7. Replica evidence matches the expected backup metadata.

The workstation coordinates retention because it can verify
both the remote replica and the local offsite copy.

### Dry-run

On S1:

```bash
./data/backup/retention.sh --dry-run
```

On the workstation:

```bash
./data/backup/retention_offsite.sh --dry-run
```

### Apply retention

On the workstation:

```bash
./data/backup/retention_offsite.sh --apply
```

The apply mode performs real deletions on S1 only for
eligible backups with verified replica evidence.

The S2 and workstation copies are not deleted.

### Retention tests

```bash
./tests/data/test_retention.sh
```

Six retention tests validate conservative deletion rules,
integrity checks and preservation of backups without
sufficient replication evidence.

Production backups are not artificially aged for testing.

Retention does not delete PostgreSQL feature rows or
other application data.

Manual legacy dumps are outside the automated backup
retention policy.

## 9. Isolated PostgreSQL restoration

The restore procedure runs on the personal workstation.

It supports two independent encrypted-backup sources:

- `s2`: retrieve the archive from CloudLab S2 over SSH (default).
- `offsite`: use the local encrypted workstation replica without
  SSH access to S1 or S2.

Both modes decrypt and verify the original archive.

PostgreSQL is restored into a disposable Docker container.

The restore environment has:

- No production database connection.
- No published PostgreSQL port.
- No network access.
- No production data volume.
- An independent PostgreSQL instance.

The original PostgreSQL bootstrap role is preserved when
restoring global objects.

Only the duplicate creation statement for the already
existing bootstrap role is omitted.

This preserves original ownership and role grant semantics.

### Restore command

```bash
cd ~/Projects/aiops-pfs

export GPG_TTY=$(tty)

./data/backup/restore_postgres.sh "$BACKUP_ID"
```

For a disaster-recovery test where the entire CloudLab environment
is unavailable, restore from the independent workstation copy:

```bash
./data/backup/restore_postgres.sh "$BACKUP_ID" offsite
```

Offsite mode reads `~/.local/share/aiops/m2-backups/$BACKUP_ID/`,
verifies the local encrypted archive checksum, decrypts it with the
offline GPG key and restores it into the same isolated Docker
PostgreSQL environment. No SSH command or CloudLab host is used.

The restoration procedure validates:

- Encrypted archive checksum.
- Decrypted backup integrity.
- PostgreSQL archive restoration.
- Global roles and grants.
- Table row counts.
- ETL cursor restoration.
- Service privileges.
- Exclusion of original role password hashes.
- RPO and RTO objectives.

### Expected outcome

```text
RPO: PASS
RTO: PASS

ALL POSTGRESQL RESTORE VERIFICATIONS PASSED
```

The disposable PostgreSQL instance is removed after the test.

### Restore reports

Generated reports are stored under:

```text
~/.local/share/aiops/m2-restore-reports/
```

Selected reports are versioned under:

```text
docs/m2/evidence/
```

Database archives, encryption private keys and service
credentials must never be committed to Git.

## 10. Recovery results

The initial CloudLab recovery simulation was performed on
December 20, 2026.

Backup identifier:

```text
aiops-20261220T232321Z-180670
```

| Indicator | Target | Measured | Result |
|-----------|--------|----------|--------|
| RPO | <= 3600 s | 1126.841 s | PASS |
| RTO | <= 900 s | 14 s | PASS |
| Archive integrity | Valid SHA-256 | Verified | PASS |
| Table counts | Exact match | 8 tables | PASS |
| ETL cursor | Exact match | Restored | PASS |
| PostgreSQL privileges | Preserved | Verified | PASS |
| Role password hashes | Excluded | Verified | PASS |

### Initial restored table counts

| Table | Rows |
|-------|------|
| targets | 4 |
| features | 1352 |
| cursors | 1 |
| experiment_runs | 8 |
| analysis_results | 0 |
| incidents | 0 |
| incident_events | 0 |
| notifications | 0 |

The restored Prometheus watermark was:

```text
2026-12-20T23:23:00+00:00
```

Initial recovery evidence:

[Restore report](evidence/restore-20261220.json)

An additional end-to-end restore was performed using
a newer backup after the automated services were deployed.

The corresponding report is available in
`evidence/restore-integration-*.json`.

### Independent offsite restore on December 26, 2026

The latest encrypted backup available on S2 was retrieved to the
workstation and restored using the independent `offsite` source. The
restore stage did not contact CloudLab: the encrypted file was read
from the local workstation copy and PostgreSQL ran in an isolated Docker
container with no network or published ports. The end-to-end restore was
repeated with a PATH-precedent `ssh` shim that exits with status 97 if
invoked; the shim was never invoked. The preceding retrieval had validated
the S2 metadata and checksum before publishing the local copy.

| Indicator | Target | Measured | Result |
|-----------|--------|----------|--------|
| Backup snapshot | — | 2026-12-26 20:30:00 UTC | Verified |
| RPO | <= 3600 s | 1776.494 s | PASS |
| RTO | <= 900 s | 5 s | PASS |
| Encrypted archive SHA-256 | Match S2 copy | `933f240487e4125b55dd0d9d38a5975bbe0040ed00d619a132b6eb4b531d67` | PASS |
| Table counts | Exact match | 8 tables | PASS |
| ETL cursors | Exact match | 2 cursors | PASS |
| Service privileges | Preserved | Verified | PASS |
| Role password hashes | Excluded | Verified | PASS |

Detailed machine-readable evidence:
[Independent offsite restore report](evidence/restore-offsite-20261226T203000Z-1839173.json)

At the time of this check, the latest 20 S2 backups were published at
30-minute intervals through `aiops-20261226T203000Z-1839173`. The workstation
`aiops-m2-offsite.timer` was disabled, so the newest copy was retrieved
manually. Enablement of that user timer remains an operator action.

These results demonstrate successful isolated recovery
under the tested conditions.

They do not establish guaranteed recovery times for every
possible disaster or future database size.

## 11. End-to-end integration tests

| Test | Validation | Result |
|------|------------|--------|
| T01 | Shell and systemd configuration validation | PASS |
| T02 | PostgreSQL backup through systemd | PASS |
| T03 | S1 to S2 to workstation replication | PASS |
| T04 | Identical encrypted archive checksums | PASS |
| T05 | Replication idempotence | PASS |
| T06 | Isolated restore and RPO/RTO validation | PASS |
| T07 | Recovery of the local offsite archive | PASS |
| T08 | Continuous ETL watermark advancement | PASS |
| T09 | Four enabled and active systemd timers | PASS |
| T10 | Retention tests and dry-run | PASS |

The production PostgreSQL and ETL services remained
operational during the integration workflow.

The tests are described as reported by the M2 operator.

## 12. Disposable failure scenarios

The disposable scenarios are implemented in:

```text
tests/data/test_disposable_scenarios.sh
```

They were executed on the personal workstation and S3
(CloudLab node2).

No production database, host filesystem or lab-api
container was intentionally stopped or filled.

### Scenario A: Disposable filesystem pressure

The scenario creates a bounded 32 MiB tmpfs filesystem.

| Phase | Behaviour |
|-------|-----------|
| Baseline | Measure initial filesystem usage |
| Fault | Write 26 MiB into the disposable filesystem |
| Recovery | Remove the temporary payload |

Validation criteria:

- Filesystem capacity is limited to 32 MiB.
- Occupation exceeds the 80% threshold.
- Occupation does not exceed the 85% safety limit.
- Original space usage is restored.
- Disposable resources are removed.

Result: PASS.

This scenario validates bounded filesystem occupancy
and space recovery.

It does not generate actual SSD pressure or a real
host-level disk saturation event.

### Scenario B: Disposable PostgreSQL unavailability

A temporary PostgreSQL instance and a separate client
are created on an internal Docker network.

No PostgreSQL port is published.

The scenario:

1. Creates three synthetic database rows.
2. Records the baseline row count and SHA-256 checksum.
3. Stops the disposable PostgreSQL container.
4. Verifies that a database query fails.
5. Restarts the disposable PostgreSQL container.
6. Verifies successful reconnection.
7. Compares restored row counts and checksums.
8. Removes the disposable resources.

Result: PASS.

The scenario validates database unavailability,
reconnection and persistence across a controlled restart.

### Reproduce the scenarios

On the workstation:

```bash
./tests/data/test_disposable_scenarios.sh
```

On CloudLab, within an authorized experimental period:

```bash
AIOPS_DOCKER_SUDO=1 \
  bash test_disposable_scenarios.sh
```

CloudLab evidence:

[Disposable scenario results](evidence/disposable-scenarios-cloudlab.log)

These scenarios are M2 resilience tests.

They are not supervised ML datasets and do not establish
end-to-end Prometheus anomaly detection for disk or
database failures.

## 13. Disaster recovery runbook

### Case A: PostgreSQL failure while S1 remains available

1. Coordinate the recovery with the other project members.
2. Identify the cause and scope of failure.
3. Select the most recent verified recovery point.
4. Restore the backup into an isolated environment.
5. Validate counts, checksums, cursors and permissions.
6. Prepare a replacement PostgreSQL instance.
7. Reconfigure service authentication and TLS.
8. Perform an authorized service cutover.
9. Validate ETL, ML and API connectivity.

Never automatically overwrite the production database
with the recovery test script.

### Case B: Loss of S1

1. Locate the latest encrypted backup available on S2.
2. Verify its checksum and recipient fingerprint.
3. Retrieve and decrypt it on a trusted workstation.
4. Restore and validate it in an isolated environment.
5. Prepare replacement infrastructure.
6. Reconfigure private network access and firewall rules.
7. Reconfigure PostgreSQL service credentials and TLS.
8. Resume ETL from the restored committed watermark.
9. Verify downstream ML and API workers.

Prometheus history may allow missing feature windows
to be reprocessed, depending on retained source data.

### Case C: Loss of the CloudLab experiment

1. Locate the latest encrypted off-CloudLab backup.
2. Recover access to the authorized GPG private key.
3. Verify the archive checksum.
4. Decrypt and validate the backup.
5. Rebuild the required infrastructure.
6. Restore PostgreSQL and required roles.
7. Reconfigure credentials and TLS.
8. Reconnect the ETL, ML, API and Grafana services.
9. Measure the complete recovery duration.

Full infrastructure reconstruction is outside the
isolated PostgreSQL RTO measurement.

## 14. GPG key recovery

The encrypted backups depend on the corresponding
GPG private key.

The private key is maintained on the trusted workstation,
in the configured GPG home:

```text
~/.config/aiops/m2-backup-gnupg/
```

The following recovery precautions are required:

- Maintain a protected offline copy of the private key.
- Store it on separate encrypted offline media.
- Preserve the associated passphrase through an approved
  recovery process.
- Record the expected public fingerprint.
- Test import and decryption in an isolated environment.
- Never commit private key material to Git.
- Never distribute private keys to the backup servers.

The protected offline key copy and its recovery test must
be tracked separately.

They are not established by the PostgreSQL restore report.

Loss of the private key would make the corresponding
encrypted archives unrecoverable.

## 15. PostgreSQL credential recovery

PostgreSQL role definitions and privilege information are
included in the backup workflow.

Original role password hashes are intentionally excluded.

The service login accounts must therefore be reconfigured
when recovering into a new production instance.

Accounts include:

- `aiops_ingest_svc`
- `aiops_ml_svc`
- `aiops_api_svc`
- `aiops_grafana_svc`

Recovery requires:

1. Secure retrieval or regeneration of service credentials.
2. Validation of role membership and least-privilege grants.
3. Reconfiguration of PostgreSQL authentication rules.
4. Recovery or reissuance of server TLS certificates.
5. Distribution of trusted CA certificates.
6. Verification of encrypted client connections.
7. Updating service configuration without exposing secrets.

Passwords, private keys and sensitive configuration
must remain outside Git.

## 16. Operational limitations

- Logical backups are used; continuous WAL archiving and
  point-in-time recovery are not implemented.
- The workstation must be available for offsite replication
  and coordinated retention.
- Scheduled replication selects the latest backup;
  missed intermediate replicas may require manual transfer.
- RPO measurements depend on available verified snapshots.
- Restore time may increase as database volume grows.
- Global role definitions are captured separately from the
  exported database snapshot.
- Archive checksums and table counts do not constitute
  exhaustive row-by-row validation of every production table.
- Replica checksums detect corruption but do not replace
  independent access control and protected key management.
- PostgreSQL credentials and TLS must be restored separately.
- Backups do not include the entire AIOps infrastructure.
- S2 belongs to the same CloudLab experiment and is therefore
  not sufficient as the only disaster recovery location.

## 17. Acceptance criteria and status

| Acceptance criterion | Status |
|----------------------|--------|
| Consistent PostgreSQL logical backup | Validated |
| Protected copy on S2 | Validated |
| Encrypted off-CloudLab copy | Validated |
| Automated backup scheduling | Validated |
| Replica-aware retention | Validated |
| Restoration into a distinct PostgreSQL instance | Validated |
| RPO measurement | Validated |
| RTO measurement | Validated |
| Restored row counts and archive checksums | Validated |
| Disposable filesystem scenario | Validated |
| Disposable database scenario | Validated |
| End-to-end integration tests | Validated |
| Recovery documentation | Available |
| Independent pull request review | Pending |

The implementation and reported test evidence satisfy
the technical scope of issue #14, subject to team review
and acceptance of the documented scenario limitations.

## 18. References

- PostgreSQL documentation:
  https://www.postgresql.org/docs/17/backup.html
- pg_dump:
  https://www.postgresql.org/docs/17/app-pgdump.html
- pg_restore:
  https://www.postgresql.org/docs/17/app-pgrestore.html
- pg_dumpall:
  https://www.postgresql.org/docs/17/app-pgdumpall.html
- Issue #14:
  https://github.com/aliiios/aiops-pfs/issues/14
