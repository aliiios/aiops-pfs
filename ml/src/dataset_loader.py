import csv
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID

from ml.src.input_validation import (
    ALL_METRICS,
    FeatureWindow,
    validate_feature_window,
)

PARTITIONS = ("train", "validation", "test")

FEATURE_COLUMNS = (
    "target_id",
    "window_end",
    *ALL_METRICS,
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


@dataclass(frozen=True)
class DatasetExample:
    window: FeatureWindow
    run_id: str
    label: str
    phase: str | None
    evidence_ref: str


def read_csv(
    path: Path,
    expected_columns: tuple[str, ...],
) -> list[dict]:
    """Read a CSV file with an explicit column contract."""
    with path.open(encoding="utf-8", newline="") as source:
        reader = csv.DictReader(source)

        if reader.fieldnames != list(expected_columns):
            raise ValueError(f"Unexpected CSV columns: {path.name}")

        rows = []

        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"Malformed CSV row: {path.name}")

            rows.append(row)

        return rows


def parse_feature_row(row: dict) -> FeatureWindow:
    """Convert the CSV representation into an M2 feature window."""
    typed = dict(row)

    typed["schema_version"] = int(row["schema_version"])
    typed["counts"] = json.loads(row["counts"])

    for name in ALL_METRICS:
        raw = row[name]

        if raw == "":
            typed[name] = None
        elif name == "availability":
            typed[name] = int(raw)
        else:
            typed[name] = float(raw)

    window = validate_feature_window(typed)

    if window.quality != "valid":
        raise ValueError("Dataset contains a non-valid feature window")

    return window


def parse_label_key(row: dict) -> tuple[str, datetime]:
    timestamp = datetime.fromisoformat(row["window_end"])

    if timestamp.utcoffset() != timedelta(0):
        raise ValueError("Ground-truth timestamp must be UTC")

    if timestamp.second or timestamp.microsecond:
        raise ValueError("Ground-truth window must be minute aligned")

    return row["target_id"], timestamp


def load_partition(
    root: Path,
    partition: str,
) -> tuple[DatasetExample, ...]:
    """Join validated features and ground truth by target and minute."""
    if partition not in PARTITIONS:
        raise ValueError("Unknown dataset partition")

    directory = root / partition

    feature_rows = read_csv(
        directory / "features.csv",
        FEATURE_COLUMNS,
    )

    label_rows = read_csv(
        directory / "ground_truth.csv",
        GROUND_TRUTH_COLUMNS,
    )

    features = {}

    for row in feature_rows:
        window = parse_feature_row(row)
        key = window.target_id, window.window_end

        if key in features:
            raise ValueError("Duplicate feature window")

        features[key] = window

    labels = {}

    for row in label_rows:
        key = parse_label_key(row)

        if key in labels:
            raise ValueError("Duplicate ground-truth window")

        label = row["label"]
        phase = row["phase"] or None

        if label not in ("normal", "anomaly"):
            raise ValueError("Invalid ground-truth label")

        if phase not in (None, "baseline", "fault"):
            raise ValueError("Excluded or unknown experimental phase")

        if phase == "baseline" and label != "normal":
            raise ValueError("Invalid baseline label")

        if phase == "fault" and label != "anomaly":
            raise ValueError("Invalid fault label")

        if partition == "train" and (label != "normal" or phase is not None):
            raise ValueError("Training requires healthy unphased runs")

        if not row["evidence_ref"].strip():
            raise ValueError("Missing ground-truth evidence")

        row["run_id"] = str(UUID(row["run_id"]))
        labels[key] = row

    if features.keys() != labels.keys():
        raise ValueError("Features and ground truth are not aligned")

    examples = []

    for key, window in features.items():
        row = labels[key]

        examples.append(
            DatasetExample(
                window=window,
                run_id=row["run_id"],
                label=row["label"],
                phase=row["phase"] or None,
                evidence_ref=row["evidence_ref"],
            )
        )

    return tuple(
        sorted(
            examples,
            key=lambda item: (
                item.window.window_end,
                item.window.target_id,
            ),
        )
    )
