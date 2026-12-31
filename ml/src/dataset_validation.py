import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from ml.src.dataset_loader import (
    FEATURE_COLUMNS,
    GROUND_TRUTH_COLUMNS,
    PARTITIONS,
    DatasetExample,
    load_partition,
    parse_label_key,
    read_csv,
)

AUDIT_COLUMNS = (
    *GROUND_TRUTH_COLUMNS,
    "assignment_status",
    "assignment_reason",
    "exclusion_reason",
)

DATA_FILES = {
    f"{partition}/{filename}"
    for partition in PARTITIONS
    for filename in ("features.csv", "ground_truth.csv")
} | {"phase_audit.csv"}

WINDOW = timedelta(seconds=60)

HEALTHY_SCENARIOS = frozenset(
    {
        "healthy_variable",
        "healthy_low_extended",
    }
)


@dataclass(frozen=True)
class VerifiedDataset:
    version: str
    manifest_sha256: str
    partitions: dict[str, tuple[DatasetExample, ...]]


def sha256_file(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def verify_checksums(root: Path, *, development_only: bool = False) -> dict:
    """Verify the published manifest and all dataset files."""
    expected = DATA_FILES | {"manifest.json"}
    hashes = {}

    for line in (root / "SHA256SUMS").read_text().splitlines():
        digest, separator, name = line.partition("  ")

        if (
            not separator
            or name not in expected
            or name in hashes
            or len(digest) != 64
            or any(c not in "0123456789abcdef" for c in digest)
        ):
            raise ValueError("Invalid checksum manifest")

        hashes[name] = digest

    if set(hashes) != expected:
        raise ValueError("Incomplete checksum manifest")

    verified_names = (
        {
            name
            for name in expected
            if name.startswith(("train/", "validation/")) or name == "manifest.json"
        }
        if development_only
        else expected
    )

    for name in verified_names:
        digest = hashes[name]

        if sha256_file(root / name) != digest:
            raise ValueError(f"SHA-256 mismatch: {name}")

    manifest = json.loads((root / "manifest.json").read_text())

    if set(manifest["files"]) != DATA_FILES:
        raise ValueError("Unexpected manifest file inventory")

    for name, metadata in manifest["files"].items():
        if metadata["sha256"] != hashes[name] or (
            name in verified_names
            and metadata["size_bytes"] != (root / name).stat().st_size
        ):
            raise ValueError(f"File metadata mismatch: {name}")

    return manifest


def utc_timestamp(value: str) -> datetime:
    timestamp = datetime.fromisoformat(value)

    if timestamp.utcoffset() != timedelta(0):
        raise ValueError("Manifest timestamps must be UTC")

    return timestamp


def validate_split_policy(manifest: dict) -> timedelta:
    policy = manifest["split_policy"]

    if policy["method"] != "chronological_by_run":
        raise ValueError("Unsupported split policy")

    if policy["training_labels"] != ["normal"]:
        raise ValueError("Training policy is not healthy-only")

    if policy["phased_runs"] != "evaluation_only":
        raise ValueError("Phased runs must be evaluation-only")

    history = policy["history_s"]
    horizon = policy["forecast_horizon_s"]

    if (
        type(history) is not int
        or type(horizon) is not int
        or history < 360
        or horizon < 300
        or policy["embargo_s"] != history + horizon
    ):
        raise ValueError("Insufficient or inconsistent temporal embargo")

    embargo = timedelta(seconds=policy["embargo_s"])

    train_end = utc_timestamp(policy["train_end"])
    validation_end = utc_timestamp(policy["validation_end"])

    if train_end + embargo >= validation_end:
        raise ValueError("Invalid partition boundaries")

    return embargo


def validate_run(
    run: dict,
    partition: str,
    manifest: dict,
    embargo: timedelta,
) -> tuple[datetime, datetime]:
    start = utc_timestamp(run["start_utc"])
    end = utc_timestamp(run["end_utc"])

    policy = manifest["split_policy"]
    train_end = utc_timestamp(policy["train_end"])
    validation_end = utc_timestamp(policy["validation_end"])

    if end <= start or run["partition"] != partition:
        raise ValueError("Invalid run metadata")

    scenario = run.get("scenario")

    if not isinstance(scenario, str) or not scenario.strip():
        raise ValueError("Missing experiment scenario")

    if partition == "train":
        if scenario not in HEALTHY_SCENARIOS:
            raise ValueError("Training requires an approved healthy scenario")

        valid = end <= train_end
    elif partition == "validation":
        valid = start >= train_end + embargo and end <= validation_end
    else:
        valid = start >= validation_end + embargo

    if not valid:
        raise ValueError("Run crosses partition boundary or embargo")

    return start, end


def load_verified_dataset(root: Path) -> VerifiedDataset:
    """Load a complete immutable M2 dataset without data leakage."""
    return _load_dataset(root)


def load_verified_development_dataset(
    root: Path, expected_sha256: str
) -> VerifiedDataset:
    """Verify and load development partitions without reading held-out files."""
    if sha256_file(root / "manifest.json") != expected_sha256:
        raise ValueError("Approved dataset manifest SHA-256 mismatch")

    dataset = _load_dataset(root, development_only=True)

    if dataset.manifest_sha256 != expected_sha256:
        raise ValueError("Dataset manifest changed during validation")

    return dataset


def _load_dataset(root: Path, *, development_only: bool = False) -> VerifiedDataset:
    manifest = verify_checksums(root, development_only=development_only)

    if manifest["manifest_version"] != 2:
        raise ValueError("Unsupported manifest version")

    if manifest["feature_schema_version"] != 1:
        raise ValueError("Unsupported feature schema")

    if manifest["dataset_version"] != root.name:
        raise ValueError("Dataset directory and version mismatch")

    if (
        manifest["format"]["type"] != "csv"
        or manifest["format"]["encoding"] != "utf-8"
        or manifest["format"]["null_representation"] != ""
        or manifest["format"]["feature_columns"] != list(FEATURE_COLUMNS)
        or manifest["format"]["ground_truth_columns"] != list(GROUND_TRUTH_COLUMNS)
        or manifest["format"]["phase_audit_columns"] != list(AUDIT_COLUMNS)
    ):
        raise ValueError("Unsupported dataset format")

    embargo = validate_split_policy(manifest)

    registered_runs = {run["run_id"]: run for run in manifest["runs"]}

    if len(registered_runs) != len(manifest["runs"]):
        raise ValueError("Duplicate manifest run")

    loaded = {}
    seen_runs = set()
    seen_keys = set()

    selected_partitions = ("train", "validation") if development_only else PARTITIONS

    for partition in selected_partitions:
        examples = load_partition(root, partition)
        metadata = manifest["partitions"][partition]

        if not examples:
            raise ValueError(f"Empty partition: {partition}")

        run_ids = {item.run_id for item in examples}

        if seen_runs & run_ids:
            raise ValueError("Run leakage across partitions")

        if (
            metadata["row_count"] != len(examples)
            or metadata["run_count"] != len(run_ids)
            or set(metadata["run_ids"]) != run_ids
            or metadata["label_counts"]
            != dict(Counter(item.label for item in examples))
            or metadata["phase_counts"]
            != dict(Counter(item.phase or "unphased" for item in examples))
            or utc_timestamp(metadata["first_window"]) != examples[0].window.window_end
            or utc_timestamp(metadata["last_window"]) != examples[-1].window.window_end
        ):
            raise ValueError(f"Partition metadata mismatch: {partition}")

        for item in examples:
            window = item.window
            key = window.target_id, window.window_end

            if key in seen_keys:
                raise ValueError("Feature leakage across partitions")

            run = registered_runs.get(item.run_id)

            if run is None or run["target_id"] != window.target_id:
                raise ValueError("Missing or incompatible run metadata")

            start, end = validate_run(run, partition, manifest, embargo)

            if run["scenario"] in HEALTHY_SCENARIOS and (
                item.label != "normal" or item.phase is not None
            ):
                raise ValueError("Healthy scenario must have normal unphased labels")

            if window.window_end - WINDOW < start or window.window_end > end:
                raise ValueError("Feature window is outside its run")

            seen_keys.add(key)

        seen_runs.update(run_ids)
        loaded[partition] = examples

    if development_only:
        heldout_runs = {
            run_id
            for run_id, run in registered_runs.items()
            if run["partition"] == "test"
        }

        declared_test = manifest["partitions"]["test"]

        if (
            heldout_runs != set(declared_test["run_ids"])
            or declared_test["run_count"] != len(heldout_runs)
            or heldout_runs & seen_runs
        ):
            raise ValueError("Invalid held-out run inventory")

        for run_id in heldout_runs:
            validate_run(registered_runs[run_id], "test", manifest, embargo)

        if seen_runs | heldout_runs != set(registered_runs):
            raise ValueError("Manifest contains unreferenced runs")

        return VerifiedDataset(
            version=manifest["dataset_version"],
            manifest_sha256=sha256_file(root / "manifest.json"),
            partitions=loaded,
        )

    if seen_runs != set(registered_runs):
        raise ValueError("Manifest contains unreferenced runs")

    audit = read_csv(root / "phase_audit.csv", AUDIT_COLUMNS)
    audit_keys = {parse_label_key(row) for row in audit}

    if len(audit_keys) != len(audit) or seen_keys & audit_keys:
        raise ValueError("Invalid exclusion audit")

    exclusion_counts = dict(Counter(row["exclusion_reason"] for row in audit))

    if (
        manifest["total_rows"] != len(seen_keys)
        or manifest["phase_audit"]["row_count"] != len(audit)
        or manifest["exclusion_counts"] != exclusion_counts
        or manifest["source"]["feature_count"] != len(seen_keys) + len(audit)
    ):
        raise ValueError("Dataset feature accounting mismatch")

    return VerifiedDataset(
        version=manifest["dataset_version"],
        manifest_sha256=sha256_file(root / "manifest.json"),
        partitions=loaded,
    )


def contiguous_segments(
    examples: tuple[DatasetExample, ...],
) -> tuple[tuple[DatasetExample, ...], ...]:
    """Group only consecutive windows from the same target and run."""
    ordered = sorted(
        examples,
        key=lambda item: (
            item.window.target_id,
            item.run_id,
            item.window.window_end,
        ),
    )

    segments: list[list[DatasetExample]] = []

    for item in ordered:
        if not segments:
            segments.append([item])
            continue

        previous = segments[-1][-1]

        consecutive = (
            item.window.target_id == previous.window.target_id
            and item.run_id == previous.run_id
            and item.window.window_end - previous.window.window_end == WINDOW
        )

        if consecutive:
            segments[-1].append(item)
        else:
            segments.append([item])

    return tuple(tuple(segment) for segment in segments)
