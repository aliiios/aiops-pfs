"""Export immutable, versioned ML datasets with integrity checks."""

import csv
import hashlib
import json
import math
import re
import shutil
import tempfile

from collections import Counter
from pathlib import Path

from data.datasets.dataset_reader import (
    DatasetSnapshot,
    METRIC_COLUMNS,
)

from data.datasets.dataset_splitter import (
    PARTITIONS,
    SplitResult,
)


MANIFEST_VERSION = 1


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

    return {
        "target_id": assignment.target_id,
        "window_end": (
            assignment.window_end.isoformat()
        ),
        "run_id": assignment.run_id,
        "label": assignment.label,
        "evidence_ref": assignment.evidence_ref,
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
        (feature.target_id, feature.window_end):
        feature
        for feature in snapshot.features
    }

    if len(source_features) != len(snapshot.features):
        raise DatasetExportError(
            "Duplicate source feature keys"
        )

    exported_keys = set()
    observed_run_partitions = {}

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

    excluded_count = sum(
        result.exclusion_counts.values()
    )

    if (
        len(exported_keys) + excluded_count
        != len(snapshot.features)
    ):
        raise DatasetExportError(
            "Feature accounting is inconsistent"
        )


def write_partition(
    directory: Path,
    rows: list,
) -> dict:

    directory.mkdir()

    feature_path = directory / "features.csv"

    truth_path = directory / "ground_truth.csv"

    labels = Counter()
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
            "start_utc": run.start_utc.isoformat(),
            "end_utc": run.end_utc.isoformat(),
            "config_hash": run.config_hash,
            "partition": partition,
        })

    if len(selected_runs) != len(result.run_partitions):
        raise DatasetExportError(
            "Selected run metadata is incomplete"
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
        },

        "partitions": partition_metadata,
        "runs": selected_runs,
        "total_rows": result.total_rows,
        "exclusion_counts": result.exclusion_counts,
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

    try:

        lock.mkdir()

    except FileExistsError as exc:

        raise DatasetExportError(
            "Dataset publication already locked"
        ) from exc

    staging = None

    try:

        if destination.exists():
            raise DatasetExportError(
                f"Dataset already exists: {destination}"
            )

        staging = Path(
            tempfile.mkdtemp(
                prefix=f".{version}-",
                dir=output_root,
            )
        )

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

        if staging is not None and staging.exists():
            shutil.rmtree(staging)

        lock.rmdir()
