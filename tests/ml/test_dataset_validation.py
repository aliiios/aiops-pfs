import csv
import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from ml.src.dataset_loader import (
    FEATURE_COLUMNS,
    GROUND_TRUTH_COLUMNS,
    PARTITIONS,
)
from ml.src.dataset_validation import (
    AUDIT_COLUMNS,
    DATA_FILES,
    contiguous_segments,
    load_verified_dataset,
    sha256_file,
)

ROOT = Path(__file__).resolve().parents[2]


def write_csv(path, columns, rows):
    with path.open("w", encoding="utf-8", newline="") as source:
        writer = csv.DictWriter(source, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def publish_manifest(root, manifest):
    manifest["files"] = {
        name: {
            "sha256": sha256_file(root / name),
            "size_bytes": (root / name).stat().st_size,
        }
        for name in sorted(DATA_FILES)
    }

    (root / "manifest.json").write_text(json.dumps(manifest, indent=2))

    paths = sorted(DATA_FILES | {"manifest.json"})

    (root / "SHA256SUMS").write_text(
        "".join(f"{sha256_file(root / name)}  {name}\n" for name in paths)
    )


@pytest.fixture
def dataset(tmp_path):
    root = tmp_path / "dataset-test-v1"
    root.mkdir()

    base = datetime(2026, 12, 20, 18, 0, tzinfo=UTC)
    fixture = ROOT / "contracts/fixtures/sql/feature_lab_api.json"

    partitions = {}
    runs = []

    offsets = {
        "train": (1, 2),
        "validation": (31, 32),
        "test": (65, 67),
    }

    for index, partition in enumerate(PARTITIONS, start=1):
        directory = root / partition
        directory.mkdir()

        run_id = str(UUID(int=index))
        features = []
        truth = []

        for position, offset in enumerate(offsets[partition]):
            timestamp = base + timedelta(minutes=offset)
            feature = json.loads(fixture.read_text())

            feature["window_end"] = timestamp.isoformat()
            feature["ingested_at"] = (timestamp + timedelta(seconds=20)).isoformat()

            feature["counts"] = json.dumps(feature["counts"])
            features.append(feature)

            phase = ""
            label = "normal"

            if partition == "test":
                phase = "baseline" if position == 0 else "fault"
                label = "normal" if position == 0 else "anomaly"

            truth.append(
                {
                    "target_id": feature["target_id"],
                    "window_end": feature["window_end"],
                    "run_id": run_id,
                    "label": label,
                    "phase": phase,
                    "evidence_ref": "test-evidence",
                }
            )

        write_csv(
            directory / "features.csv",
            FEATURE_COLUMNS,
            features,
        )

        write_csv(
            directory / "ground_truth.csv",
            GROUND_TRUTH_COLUMNS,
            truth,
        )

        partitions[partition] = {
            "row_count": len(features),
            "run_count": 1,
            "run_ids": [run_id],
            "label_counts": dict(Counter(r["label"] for r in truth)),
            "phase_counts": dict(Counter(r["phase"] or "unphased" for r in truth)),
            "first_window": features[0]["window_end"],
            "last_window": features[-1]["window_end"],
        }

        runs.append(
            {
                "run_id": run_id,
                "target_id": "s3.lab-api",
                "partition": partition,
                "scenario": (
                    "cpu_pressure" if partition == "test" else "healthy_variable"
                ),
                "start_utc": (
                    base + timedelta(minutes=offsets[partition][0] - 1)
                ).isoformat(),
                "end_utc": features[-1]["window_end"],
            }
        )

    audit_row = {
        "target_id": "s3.lab-api",
        "window_end": (base + timedelta(minutes=66)).isoformat(),
        "run_id": runs[-1]["run_id"],
        "label": "",
        "evidence_ref": "",
        "phase": "transition",
        "assignment_status": "excluded",
        "assignment_reason": "phase_transition",
        "exclusion_reason": "phase_transition",
    }

    write_csv(
        root / "phase_audit.csv",
        AUDIT_COLUMNS,
        [audit_row],
    )

    manifest = {
        "manifest_version": 2,
        "feature_schema_version": 1,
        "dataset_version": root.name,
        "format": {
            "type": "csv",
            "encoding": "utf-8",
            "null_representation": "",
            "feature_columns": list(FEATURE_COLUMNS),
            "ground_truth_columns": list(GROUND_TRUTH_COLUMNS),
            "phase_audit_columns": list(AUDIT_COLUMNS),
        },
        "split_policy": {
            "method": "chronological_by_run",
            "training_labels": ["normal"],
            "phased_runs": "evaluation_only",
            "history_s": 360,
            "forecast_horizon_s": 300,
            "embargo_s": 660,
            "train_end": (base + timedelta(minutes=10)).isoformat(),
            "validation_end": (base + timedelta(minutes=50)).isoformat(),
        },
        "partitions": partitions,
        "runs": runs,
        "total_rows": 6,
        "source": {"feature_count": 7},
        "phase_audit": {"row_count": 1},
        "exclusion_counts": {"phase_transition": 1},
    }

    publish_manifest(root, manifest)

    return root, manifest


def test_valid_dataset(dataset):
    root, _ = dataset
    loaded = load_verified_dataset(root)

    assert loaded.version == root.name
    assert len(loaded.partitions["train"]) == 2
    assert len(loaded.partitions["validation"]) == 2
    assert len(loaded.partitions["test"]) == 2
    assert len(loaded.manifest_sha256) == 64


def test_modified_file_rejected(dataset):
    root, _ = dataset
    path = root / "train/features.csv"

    path.write_text(path.read_text() + "\n")

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        load_verified_dataset(root)


def test_insufficient_embargo_rejected(dataset):
    root, manifest = dataset

    manifest["split_policy"]["embargo_s"] = 60
    publish_manifest(root, manifest)

    with pytest.raises(ValueError, match="temporal embargo"):
        load_verified_dataset(root)


def test_partition_metadata_mismatch(dataset):
    root, manifest = dataset

    manifest["partitions"]["train"]["row_count"] = 10
    publish_manifest(root, manifest)

    with pytest.raises(ValueError, match="Partition metadata"):
        load_verified_dataset(root)


def test_cross_partition_run_leakage(dataset):
    root, manifest = dataset

    path = root / "validation/ground_truth.csv"
    original = manifest["runs"][1]["run_id"]
    replacement = manifest["runs"][0]["run_id"]

    path.write_text(path.read_text().replace(original, replacement))
    publish_manifest(root, manifest)

    with pytest.raises(ValueError, match="Run leakage"):
        load_verified_dataset(root)


def test_run_inside_embargo_rejected(dataset):
    root, manifest = dataset

    manifest["runs"][1]["start_utc"] = "2026-12-20T18:15:00+00:00"

    publish_manifest(root, manifest)

    with pytest.raises(ValueError, match="boundary or embargo"):
        load_verified_dataset(root)


def test_source_accounting_mismatch(dataset):
    root, manifest = dataset

    manifest["source"]["feature_count"] = 100
    publish_manifest(root, manifest)

    with pytest.raises(ValueError, match="feature accounting"):
        load_verified_dataset(root)


def test_contiguous_training_windows(dataset):
    root, _ = dataset
    loaded = load_verified_dataset(root)

    segments = contiguous_segments(loaded.partitions["train"])

    assert len(segments) == 1
    assert len(segments[0]) == 2


def test_excluded_gap_splits_history(dataset):
    root, _ = dataset
    loaded = load_verified_dataset(root)

    segments = contiguous_segments(loaded.partitions["test"])

    assert len(segments) == 2
    assert all(len(segment) == 1 for segment in segments)


def test_runs_are_never_combined(dataset):
    root, _ = dataset
    loaded = load_verified_dataset(root)

    combined = loaded.partitions["train"] + loaded.partitions["validation"]

    segments = contiguous_segments(combined)

    assert len(segments) == 2


def test_empty_history():
    assert contiguous_segments(()) == ()


@pytest.mark.parametrize(
    "scenario",
    ["cpu_pressure", "ram_pressure", "unknown", "", None],
)
def test_non_healthy_scenario_rejected_from_training(dataset, scenario):
    root, manifest = dataset
    manifest["runs"][0]["scenario"] = scenario
    publish_manifest(root, manifest)

    with pytest.raises(ValueError, match="scenario"):
        load_verified_dataset(root)


def test_missing_scenario_rejected_from_training(dataset):
    root, manifest = dataset
    del manifest["runs"][0]["scenario"]
    publish_manifest(root, manifest)

    with pytest.raises(ValueError, match="scenario"):
        load_verified_dataset(root)


def test_healthy_scenario_cannot_contain_fault_labels(dataset):
    root, manifest = dataset
    manifest["runs"][-1]["scenario"] = "healthy_variable"
    publish_manifest(root, manifest)

    with pytest.raises(ValueError, match="Healthy scenario"):
        load_verified_dataset(root)


def test_development_loader_never_requires_test_files(dataset):
    from ml.src.dataset_validation import (
        load_verified_development_dataset,
    )

    root, _ = dataset

    digest = sha256_file(root / "manifest.json")

    (root / "test/features.csv").unlink()
    (root / "test/ground_truth.csv").unlink()
    (root / "phase_audit.csv").unlink()

    loaded = load_verified_development_dataset(root, digest)

    assert set(loaded.partitions) == {"train", "validation"}

    with pytest.raises(FileNotFoundError):
        load_verified_dataset(root)


def test_development_loader_rejects_wrong_manifest_hash(dataset):
    from ml.src.dataset_validation import (
        load_verified_development_dataset,
    )

    root, _ = dataset

    with pytest.raises(ValueError, match="manifest SHA-256"):
        load_verified_development_dataset(root, "0" * 64)


def test_development_loader_rejects_modified_training(dataset):
    from ml.src.dataset_validation import (
        load_verified_development_dataset,
    )

    root, _ = dataset
    digest = sha256_file(root / "manifest.json")

    path = root / "train/features.csv"
    path.write_text(path.read_text() + "\n")

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        load_verified_development_dataset(root, digest)


def test_development_loader_rejects_heldout_inventory_mismatch(dataset):
    from ml.src.dataset_validation import (
        load_verified_development_dataset,
    )

    root, manifest = dataset

    manifest["partitions"]["test"]["run_ids"] = [manifest["runs"][0]["run_id"]]

    publish_manifest(root, manifest)

    with pytest.raises(ValueError, match="held-out run inventory"):
        load_verified_development_dataset(
            root,
            sha256_file(root / "manifest.json"),
        )
