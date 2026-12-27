
"""Export immutable, versioned ML datasets with integrity checks."""

import csv
import hashlib
import fcntl
import json
import math
import os
import re
import shutil
import stat

from collections import Counter
from pathlib import Path

from data.datasets.dataset_reader import (
    DatasetSnapshot,
    METRIC_COLUMNS,
)

from data.datasets.dataset_splitter import (
    PARTITIONS,
    POLICY_EXCLUDED_RUNS,
    SplitResult,
)

from data.datasets.window_labeler import PHASE_LABELS


MANIFEST_VERSION = 2


FEATURE_COLUMNS = (
    "target_id",
    "window_end",
    *METRIC_COLUMNS,
    "counts",
    "quality",
    "schema_version",
    "ingested_at",
)


GROUND_TRUTH_COLUMNS = (
    "target_id",
    "window_end",
    "run_id",
    "label",
    "evidence_ref",
    "phase",
)


AUDIT_COLUMNS = (
    *GROUND_TRUTH_COLUMNS,
    "assignment_status",
    "assignment_reason",
    "exclusion_reason",
)


class DatasetExportError(ValueError):
    """Invalid dataset export or publication conflict."""


def sha256_file(path: Path) -> str:
    """Calculate a file SHA256 without loading it entirely."""

    digest = hashlib.sha256()

    with path.open("rb") as source:
        for chunk in iter(
            lambda: source.read(1024 * 1024),
            b"",
        ):
            digest.update(chunk)

    return digest.hexdigest()


def canonical_json(value) -> str:

    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def validate_version(version: str) -> None:

    if not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}",
        version,
    ):
        raise DatasetExportError(
            "Invalid dataset version"
        )


def validate_source_revision(revision: str) -> None:

    if not re.fullmatch(
        r"[0-9a-f]{40}",
        revision,
    ):
        raise DatasetExportError(
            "A full Git commit SHA is required"
        )


def serialize_metric(value):

    if value is None:
        return ""

    if type(value) not in {int, float}:
        raise DatasetExportError(
            "Metric must be numeric or NULL"
        )

    if not math.isfinite(value):
        raise DatasetExportError(
            "Non-finite metric value"
        )

    return value


def feature_to_csv_row(feature) -> dict:

    if set(feature.metrics) != set(METRIC_COLUMNS):
        raise DatasetExportError(
            "Feature metric columns do not match "
            "the SQL/ML contract"
        )

    row = {
        "target_id": feature.target_id,
        "window_end": feature.window_end.isoformat(),
        "counts": canonical_json(feature.counts),
        "quality": feature.quality,
        "schema_version": feature.schema_version,
        "ingested_at": feature.ingested_at.isoformat(),
    }

    for metric in METRIC_COLUMNS:

        row[metric] = serialize_metric(
            feature.metrics[metric]
        )

    return row


def ground_truth_to_csv_row(assignment) -> dict:

    if assignment.status != "eligible":
        raise DatasetExportError(
            "Only eligible ground truth can be exported"
        )

    if assignment.label not in {
        "normal", "anomaly"
    }:
        raise DatasetExportError(
            "Invalid ground-truth label"
        )

    if not assignment.run_id:
        raise DatasetExportError(
            "Missing ground-truth run ID"
        )

    if not assignment.evidence_ref:
        raise DatasetExportError(
            "Missing ground-truth evidence"
        )

    if assignment.phase is not None and (
        assignment.phase not in (
            "baseline",
            "fault",
        )
        or PHASE_LABELS[assignment.phase]
        != assignment.label
    ):
        raise DatasetExportError(
            "Invalid eligible phase or label"
        )

    return {
        "target_id": assignment.target_id,
        "window_end": (
            assignment.window_end.isoformat()
        ),
        "run_id": assignment.run_id,
        "label": assignment.label,
        "evidence_ref": assignment.evidence_ref,
        "phase": assignment.phase or "",
    }


def validate_split(
    snapshot: DatasetSnapshot,
    result: SplitResult,
) -> None:

    if set(result.partitions) != set(PARTITIONS):
        raise DatasetExportError(
            "Unexpected dataset partitions"
        )

    source_features = {
        (
            feature.target_id,
            feature.window_end,
        ): feature
        for feature in snapshot.features
    }

    if len(source_features) != len(snapshot.features):
        raise DatasetExportError(
            "Duplicate source feature keys"
        )

    exported_keys = set()
    observed_run_partitions = {}

    phased_run_ids = {
        row.assignment.run_id
        for rows in result.partitions.values()
        for row in rows
        if row.assignment.phase is not None
    }

    phased_run_ids.update(
        row.assignment.run_id
        for row in result.excluded_rows
        if row.assignment.phase is not None
    )

    for partition in PARTITIONS:

        rows = result.partitions[partition]

        if not rows:
            raise DatasetExportError(
                f"Empty partition: {partition}"
            )

        for row in rows:

            feature = row.feature
            assignment = row.assignment

            key = (
                feature.target_id,
                feature.window_end,
            )

            if key in exported_keys:
                raise DatasetExportError(
                    "Duplicate exported feature"
                )

            if source_features.get(key) != feature:
                raise DatasetExportError(
                    "Exported feature differs "
                    "from source snapshot"
                )

            if key != (
                assignment.target_id,
                assignment.window_end,
            ):
                raise DatasetExportError(
                    "Feature and ground-truth keys differ"
                )

            if feature.quality != "valid":
                raise DatasetExportError(
                    "Cannot export invalid feature quality"
                )

            if assignment.status != "eligible":
                raise DatasetExportError(
                    "Cannot export unverified ground truth"
                )

            if (
                partition == "train"
                and assignment.label != "normal"
            ):
                raise DatasetExportError(
                    "Training partition contains anomalies"
                )

            # Validate phase and label consistency.
            ground_truth_to_csv_row(assignment)

            if (
                assignment.run_id in phased_run_ids
                and assignment.phase is None
            ):
                raise DatasetExportError(
                    "Mixed whole-run and phased ground truth"
                )

            if (
                partition == "train"
                and assignment.run_id in phased_run_ids
            ):
                raise DatasetExportError(
                    "Training partition contains phased runs"
                )

            previous_partition = (
                observed_run_partitions.get(
                    assignment.run_id
                )
            )

            if (
                previous_partition is not None
                and previous_partition != partition
            ):
                raise DatasetExportError(
                    "Run leakage between partitions"
                )

            observed_run_partitions[
                assignment.run_id
            ] = partition

            exported_keys.add(key)

    if observed_run_partitions != result.run_partitions:
        raise DatasetExportError(
            "Run partition metadata is inconsistent"
        )

    # Validate every excluded window individually.
    excluded_keys = set()
    observed_exclusions = Counter()

    for item in result.excluded_rows:

        assignment = item.assignment

        key = (
            assignment.target_id,
            assignment.window_end,
        )

        if key not in source_features:
            raise DatasetExportError(
                "Unknown excluded feature"
            )

        if key in exported_keys:
            raise DatasetExportError(
                "Feature is both exported and excluded"
            )

        if key in excluded_keys:
            raise DatasetExportError(
                "Duplicate excluded feature"
            )

        if (
            not isinstance(item.reason, str)
            or not item.reason.strip()
        ):
            raise DatasetExportError(
                "Missing exclusion reason"
            )

        excluded_keys.add(key)

        observed_exclusions[item.reason] += 1

    if (
        dict(observed_exclusions)
        != result.exclusion_counts
    ):
        raise DatasetExportError(
            "Exclusion counts do not match audit rows"
        )

    # Every source window must be exported or audited.
    if (
        exported_keys | excluded_keys
        != set(source_features)
    ):
        raise DatasetExportError(
            "Feature accounting is inconsistent"
        )


def write_phase_audit(
    path: Path,
    excluded_rows: list,
) -> None:
    """Write every excluded window without exposing it to ML fitting."""

    ordered = sorted(
        excluded_rows,
        key=lambda item: (
            item.assignment.window_end,
            item.assignment.target_id,
        ),
    )

    with path.open(
        "w",
        encoding="utf-8",
        newline="",
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=AUDIT_COLUMNS,
            lineterminator="\n",
        )

        writer.writeheader()

        for item in ordered:

            assignment = item.assignment

            writer.writerow({
                "target_id": assignment.target_id,
                "window_end": (
                    assignment.window_end.isoformat()
                ),
                "run_id": assignment.run_id or "",
                "label": assignment.label or "",
                "evidence_ref": (
                    assignment.evidence_ref or ""
                ),
                "phase": assignment.phase or "",
                "assignment_status": assignment.status,
                "assignment_reason": (
                    assignment.reason or ""
                ),
                "exclusion_reason": item.reason,
            })


def write_partition(
    directory: Path,
    rows: list,
) -> dict:

    directory.mkdir()

    feature_path = directory / "features.csv"
    truth_path = directory / "ground_truth.csv"

    labels = Counter()
    phases = Counter()
    run_ids = set()

    ordered_rows = sorted(
        rows,
        key=lambda row: (
            row.feature.window_end,
            row.feature.target_id,
        ),
    )

    with (
        feature_path.open(
            "w",
            encoding="utf-8",
            newline="",
        ) as feature_file,

        truth_path.open(
            "w",
            encoding="utf-8",
            newline="",
        ) as truth_file,
    ):

        feature_writer = csv.DictWriter(
            feature_file,
            fieldnames=FEATURE_COLUMNS,
            lineterminator="\n",
        )

        truth_writer = csv.DictWriter(
            truth_file,
            fieldnames=GROUND_TRUTH_COLUMNS,
            lineterminator="\n",
        )

        feature_writer.writeheader()
        truth_writer.writeheader()

        for row in ordered_rows:

            feature_writer.writerow(
                feature_to_csv_row(row.feature)
            )

            truth_writer.writerow(
                ground_truth_to_csv_row(
                    row.assignment
                )
            )

            labels[row.assignment.label] += 1

            phases[
                row.assignment.phase or "unphased"
            ] += 1

            run_ids.add(
                row.assignment.run_id
            )

    return {
        "row_count": len(ordered_rows),
        "run_count": len(run_ids),
        "run_ids": sorted(run_ids),
        "label_counts": dict(
            sorted(labels.items())
        ),
        "phase_counts": dict(
            sorted(phases.items())
        ),
        "first_window": (
            ordered_rows[0]
            .feature.window_end.isoformat()
        ),
        "last_window": (
            ordered_rows[-1]
            .feature.window_end.isoformat()
        ),
    }


def build_manifest(
    snapshot: DatasetSnapshot,
    result: SplitResult,
    version: str,
    source_revision: str,
    partition_metadata: dict,
    checksums: dict,
) -> dict:

    selected_runs = []

    for run in sorted(
        snapshot.runs,
        key=lambda item: (
            item.start_utc,
            item.run_id,
        ),
    ):

        partition = result.run_partitions.get(
            run.run_id
        )

        if partition is None:
            continue

        selected_runs.append({
            "run_id": run.run_id,
            "target_id": run.target_id,
            "scenario": run.scenario,
            "start_utc": (
                run.start_utc.isoformat()
            ),
            "end_utc": run.end_utc.isoformat(),
            "config_hash": run.config_hash,
            "partition": partition,
        })

    if len(selected_runs) != len(result.run_partitions):
        raise DatasetExportError(
            "Selected run metadata is incomplete"
        )

    excluded_phase_counts = Counter(
        item.assignment.phase or "unphased"
        for item in result.excluded_rows
    )

    return {
        "manifest_version": MANIFEST_VERSION,
        "dataset_version": version,
        "feature_schema_version": 1,
        "source_git_commit": source_revision,

        "source": {
            "database": "aiops",
            "captured_at": (
                snapshot.captured_at.isoformat()
            ),
            "start_utc": (
                snapshot.start_utc.isoformat()
            ),
            "end_utc": (
                snapshot.end_utc.isoformat()
            ),
            "target_ids": list(
                snapshot.target_ids
            ),
            "feature_count": len(
                snapshot.features
            ),
            "run_count": len(
                snapshot.runs
            ),
        },

        "split_policy": {
            "method": "chronological_by_run",
            "train_end": (
                result.config.train_end.isoformat()
            ),
            "validation_end": (
                result.config.validation_end.isoformat()
            ),
            "history_s": result.config.history_s,
            "forecast_horizon_s": (
                result.config.forecast_horizon_s
            ),
            "embargo_s": int(
                result.config.embargo.total_seconds()
            ),
            "training_labels": ["normal"],
            "phased_runs": "evaluation_only",
            "excluded_run_ids": sorted(POLICY_EXCLUDED_RUNS),
        },

        "format": {
            "encoding": "utf-8",
            "type": "csv",
            "null_representation": "",
            "feature_columns": list(
                FEATURE_COLUMNS
            ),
            "ground_truth_columns": list(
                GROUND_TRUTH_COLUMNS
            ),
            "phase_audit_columns": list(
                AUDIT_COLUMNS
            ),
        },

        "partitions": partition_metadata,
        "runs": selected_runs,
        "excluded_runs": [
            {
                "run_id": run.run_id,
                "reason": POLICY_EXCLUDED_RUNS[run.run_id],
                "target_id": run.target_id,
                "scenario": run.scenario,
                "status": run.status,
                "start_utc": run.start_utc.isoformat(),
                "end_utc": (
                    run.end_utc.isoformat()
                    if run.end_utc is not None
                    else None
                ),
                "config_hash": run.config_hash,
            }
            for run in sorted(
                snapshot.runs,
                key=lambda item: item.run_id,
            )
            if run.run_id in POLICY_EXCLUDED_RUNS
        ],
        "total_rows": result.total_rows,
        "exclusion_counts": result.exclusion_counts,

        "phase_audit": {
            "path": "phase_audit.csv",
            "row_count": len(
                result.excluded_rows
            ),
            "phase_counts": dict(
                sorted(
                    excluded_phase_counts.items()
                )
            ),
            "reason_counts": (
                result.exclusion_counts
            ),
        },

        "files": checksums,
    }


def export_dataset(
    snapshot: DatasetSnapshot,
    result: SplitResult,
    output_root: Path,
    version: str,
    source_revision: str,
) -> Path:
    """Publish a complete dataset without overwriting a version."""

    validate_version(version)

    validate_source_revision(
        source_revision
    )

    validate_split(
        snapshot,
        result,
    )

    output_root = Path(output_root)

    output_root.mkdir(
        parents=True,
        exist_ok=True,
    )

    destination = output_root / version

    lock = (
        output_root / f".{version}.lock"
    )

    # Keep the lock file permanently. Removing it could allow
    # another process to acquire a lock on a different inode.
    try:

        lock_fd = os.open(
            lock,
            os.O_CREAT
            | os.O_RDWR
            | os.O_NOFOLLOW
            | os.O_CLOEXEC,
            0o600,
        )

    except OSError as exc:

        raise DatasetExportError(
            f"Cannot open publication lock: {lock}"
        ) from exc

    try:

        if not stat.S_ISREG(
            os.fstat(lock_fd).st_mode
        ):
            raise DatasetExportError(
                "Publication lock must be a regular file"
            )

        fcntl.flock(
            lock_fd,
            fcntl.LOCK_EX | fcntl.LOCK_NB,
        )

    except BlockingIOError as exc:

        os.close(lock_fd)

        raise DatasetExportError(
            "Dataset publication already locked"
        ) from exc

    except BaseException:

        os.close(lock_fd)

        raise

    staging = None

    try:

        if destination.exists() or destination.is_symlink():

            raise DatasetExportError(
                f"Dataset already exists: {destination}"
            )

        # A deterministic staging path allows safe recovery after
        # SIGKILL. It belongs exclusively to this dataset version.
        candidate = output_root / f".{version}.staging"

        if candidate.is_symlink():

            raise DatasetExportError(
                "Staging path must not be a symbolic link"
            )

        if candidate.exists():

            if not candidate.is_dir():

                raise DatasetExportError(
                    "Staging path must be a directory"
                )

            # The exclusive lock guarantees that no cooperating
            # publisher is currently using this staging directory.
            shutil.rmtree(candidate)

        candidate.mkdir(mode=0o700)

        staging = candidate

        partition_metadata = {}
        checksums = {}

        for partition in PARTITIONS:

            partition_metadata[
                partition
            ] = write_partition(
                staging / partition,
                result.partitions[partition],
            )

            for filename in (
                "features.csv",
                "ground_truth.csv",
            ):

                relative = (
                    f"{partition}/{filename}"
                )

                path = staging / relative

                checksums[relative] = {
                    "sha256": sha256_file(path),
                    "size_bytes": path.stat().st_size,
                }

        # Export the complete exclusion audit.
        audit_path = staging / "phase_audit.csv"

        write_phase_audit(
            audit_path,
            result.excluded_rows,
        )

        checksums["phase_audit.csv"] = {
            "sha256": sha256_file(audit_path),
            "size_bytes": audit_path.stat().st_size,
        }

        manifest = build_manifest(
            snapshot,
            result,
            version,
            source_revision,
            partition_metadata,
            checksums,
        )

        manifest_path = (
            staging / "manifest.json"
        )

        manifest_path.write_text(
            json.dumps(
                manifest,
                indent=2,
                sort_keys=True,
                ensure_ascii=False,
                allow_nan=False,
            ) + "\n",
            encoding="utf-8",
        )

        all_hashes = {
            name: metadata["sha256"]
            for name, metadata in checksums.items()
        }

        all_hashes["manifest.json"] = (
            sha256_file(manifest_path)
        )

        sums_path = staging / "SHA256SUMS"

        sums_path.write_text(
            "".join(
                f"{digest}  {name}\n"
                for name, digest
                in sorted(all_hashes.items())
            ),
            encoding="utf-8",
        )

        # Publish only after all files are ready.
        staging.rename(destination)

        return destination

    finally:

        try:

            if staging is not None and staging.exists():
                shutil.rmtree(staging)

        finally:

            # Closing the descriptor releases flock.
            # The kernel also releases it if the process dies.
            os.close(lock_fd)
