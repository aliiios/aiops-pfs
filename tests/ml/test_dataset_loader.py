import csv
import json
from pathlib import Path

import pytest

from ml.src.dataset_loader import (
    FEATURE_COLUMNS,
    GROUND_TRUTH_COLUMNS,
    load_partition,
    parse_feature_row,
)
from ml.src.feature_extraction import extract_feature_vector

ROOT = Path(__file__).resolve().parents[2]


def make_feature(profile="lab_api"):
    name = "feature_lab_api.json" if profile == "lab_api" else "feature_host.json"

    source = ROOT / "contracts" / "fixtures" / "sql" / name
    row = json.loads(source.read_text())

    return {
        key: (
            json.dumps(value)
            if key == "counts"
            else ""
            if value is None
            else str(value)
        )
        for key, value in row.items()
    }


def make_label(row, **changes):
    label = {
        "target_id": row["target_id"],
        "window_end": row["window_end"],
        "run_id": "00000000-0000-4000-8000-000000000001",
        "label": "normal",
        "evidence_ref": "synthetic-test-evidence",
        "phase": "",
    }

    label.update(changes)
    return label


def write_csv(path, columns, rows):
    with path.open("w", encoding="utf-8", newline="") as source:
        writer = csv.DictWriter(source, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def write_partition(root, partition, features, labels):
    directory = root / partition
    directory.mkdir()

    write_csv(
        directory / "features.csv",
        FEATURE_COLUMNS,
        features,
    )

    write_csv(
        directory / "ground_truth.csv",
        GROUND_TRUTH_COLUMNS,
        labels,
    )


@pytest.mark.parametrize("profile", ["host", "lab_api"])
def test_valid_feature_conversion(profile):
    row = make_feature(profile)
    window = parse_feature_row(row)
    vector = extract_feature_vector(window)

    assert window.profile == profile
    assert window.quality == "valid"
    assert vector is not None


def test_csv_null_is_preserved():
    window = parse_feature_row(make_feature())

    assert window.metrics["disk_pct"] is None
    assert window.metrics["availability"] == 1


def test_malformed_counts():
    row = make_feature()
    row["counts"] = "invalid-json"

    with pytest.raises(ValueError):
        parse_feature_row(row)


def test_load_healthy_training_partition(tmp_path):
    row = make_feature()

    write_partition(
        tmp_path,
        "train",
        [row],
        [make_label(row)],
    )

    examples = load_partition(tmp_path, "train")

    assert len(examples) == 1
    assert examples[0].label == "normal"
    assert examples[0].phase is None


def test_load_fault_for_evaluation(tmp_path):
    row = make_feature()

    write_partition(
        tmp_path,
        "test",
        [row],
        [make_label(row, label="anomaly", phase="fault")],
    )

    assert load_partition(tmp_path, "test")[0].label == "anomaly"


def test_anomaly_rejected_from_training(tmp_path):
    row = make_feature()

    write_partition(
        tmp_path,
        "train",
        [row],
        [make_label(row, label="anomaly", phase="fault")],
    )

    with pytest.raises(ValueError, match="healthy unphased"):
        load_partition(tmp_path, "train")


@pytest.mark.parametrize("phase", ["recovery", "transition"])
def test_excluded_phase_rejected(tmp_path, phase):
    row = make_feature()

    write_partition(
        tmp_path,
        "test",
        [row],
        [make_label(row, phase=phase)],
    )

    with pytest.raises(ValueError, match="experimental phase"):
        load_partition(tmp_path, "test")


def test_duplicate_features_rejected(tmp_path):
    row = make_feature()

    write_partition(
        tmp_path,
        "train",
        [row, row],
        [make_label(row)],
    )

    with pytest.raises(ValueError, match="Duplicate feature"):
        load_partition(tmp_path, "train")


def test_unaligned_labels_rejected(tmp_path):
    row = make_feature()

    write_partition(
        tmp_path,
        "train",
        [row],
        [],
    )

    with pytest.raises(ValueError, match="not aligned"):
        load_partition(tmp_path, "train")


def test_unknown_partition():
    with pytest.raises(ValueError, match="Unknown"):
        load_partition(Path("."), "unknown")
