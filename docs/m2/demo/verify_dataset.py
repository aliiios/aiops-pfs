"""Verify one staged v1 export without reading feature values into a model."""

import csv
from datetime import datetime
from hashlib import file_digest
import json
from pathlib import Path
import sys

from data.datasets.dataset_exporter import FEATURE_COLUMNS, GROUND_TRUTH_COLUMNS
from data.datasets.dataset_splitter import POLICY_EXCLUDED_RUNS

PARTITIONS = ("train", "validation", "test")


def check(condition, message):
    if not condition:
        raise ValueError(message)


def read_csv(path, fields):
    with path.open(newline="") as stream:
        reader = csv.DictReader(stream)
        check(reader.fieldnames == list(fields), f"Unexpected CSV header: {path.name}")
        return list(reader)


def verify(root):
    expected = {"manifest.json", "phase_audit.csv"} | {
        f"{partition}/{file}.csv"
        for partition in PARTITIONS for file in ("features", "ground_truth")
    }
    sums = {}
    for line in (root / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split(None, 1)
        name = name.strip()
        check(name in expected and name not in sums, f"Unexpected checksum entry: {name}")
        sums[name] = digest
    check(set(sums) == expected, "Checksum inventory differs from the v1 export")
    for name, digest in sums.items():
        with (root / name).open("rb") as stream:
            actual = file_digest(stream, "sha256").hexdigest()
        check(actual == digest, f"Checksum mismatch: {name}")

    manifest = json.loads((root / "manifest.json").read_text())
    policy = manifest["split_policy"]
    check(policy["embargo_s"] == policy["history_s"] + policy["forecast_horizon_s"], "Embargo mismatch")
    runs = {entry["run_id"]: entry for entry in manifest["runs"]}
    check(len(runs) == len(manifest["runs"]), "Duplicate run entry in manifest")
    train_end = datetime.fromisoformat(policy["train_end"])
    validation_end = datetime.fromisoformat(policy["validation_end"])
    seen_keys = set()
    seen_runs = set()
    previous_end = None
    counts = {}
    for partition in PARTITIONS:
        folder = root / partition
        features = read_csv(folder / "features.csv", FEATURE_COLUMNS)
        truth = read_csv(folder / "ground_truth.csv", GROUND_TRUTH_COLUMNS)
        feature_keys = [(row["target_id"], row["window_end"]) for row in features]
        truth_keys = [(row["target_id"], row["window_end"]) for row in truth]
        check(features and len(set(feature_keys)) == len(features), f"Empty split or duplicate feature: {partition}")
        check(all(row["quality"] == "valid" for row in features), f"Invalid window in {partition}")
        check(feature_keys == truth_keys, f"Features and truth keys differ: {partition}")
        check(seen_keys.isdisjoint(feature_keys), f"Shared feature keys: {partition}")
        seen_keys.update(feature_keys)

        run_ids = {row["run_id"] for row in truth}
        check(seen_runs.isdisjoint(run_ids), f"Shared run IDs: {partition}")
        check(not run_ids.intersection(POLICY_EXCLUDED_RUNS), f"Policy-excluded run in {partition}")
        check(run_ids == {run_id for run_id, run in runs.items() if run["partition"] == partition},
              f"Manifest run IDs differ: {partition}")
        check(all(row["target_id"] == runs[row["run_id"]]["target_id"] for row in truth),
              f"Label target differs from run target: {partition}")
        seen_runs.update(run_ids)

        labels = {row["label"] for row in truth}
        if partition == "train":
            check(labels == {"normal"} and all(not row["phase"] for row in truth), "Training contains nonhealthy labels")
            check(all(runs[run_id]["scenario"].startswith("healthy_") for run_id in run_ids),
                  "Training contains a nonhealthy scenario")
        else:
            check(labels == {"normal", "anomaly"}, f"Missing class in {partition}")
        check(all(row["phase"] in ("", "baseline", "fault") for row in truth), f"Invalid phase in {partition}")

        for run_id in run_ids:
            start, end = (datetime.fromisoformat(runs[run_id][key]) for key in ("start_utc", "end_utc"))
            if partition == "train":
                fits = end <= train_end
            elif partition == "validation":
                fits = (start - train_end).total_seconds() >= policy["embargo_s"] and end <= validation_end
            else:
                fits = (start - validation_end).total_seconds() >= policy["embargo_s"]
            check(fits, f"Run crosses split/embargo: {run_id}")
        stamps = [datetime.fromisoformat(stamp) for _, stamp in feature_keys]
        check(previous_end is None or (min(stamps) - previous_end).total_seconds() >= policy["embargo_s"],
              f"Insufficient gap before {partition}")
        previous_end = max(stamps)
        counts[partition] = len(features)

    audit = read_csv(root / "phase_audit.csv", manifest["format"]["phase_audit_columns"])
    audit_keys = [(row["target_id"], row["window_end"]) for row in audit]
    check(len(set(audit_keys)) == len(audit_keys), "Duplicate exclusion key")
    check(seen_keys.isdisjoint(audit_keys), "Exported window also appears in exclusion audit")
    check(sum(counts.values()) + len(audit) == manifest["source"]["feature_count"], "Incomplete source accounting")
    print(json.dumps({"dataset_version": manifest["dataset_version"], "verified_checksums": len(sums),
                      "manifest_sha256": sums["manifest.json"], "embargo_s": policy["embargo_s"],
                      "rows": counts, "excluded": len(audit)}, indent=2))


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
