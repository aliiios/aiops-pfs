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


def build_synthetic_profile_dataset(root, profile, *, heldout):
    """Publish a real v2 CSV fixture for integration testing."""
    root.mkdir()

    base = datetime(2020, 1, 1, tzinfo=UTC)

    fixture = ROOT / (f"contracts/fixtures/sql/feature_{profile}.json")

    template = json.loads(fixture.read_text())
    target = template["target_id"]

    partitions = {}
    runs = []

    run_specs = {
        "train": [0],
        "validation": [40],
        "test": [120, 150, 180, 210] if heldout else [],
    }

    for partition in PARTITIONS:
        directory = root / partition
        directory.mkdir()

        features = []
        truth = []
        run_ids = []

        for start in run_specs[partition]:
            run_id = str(UUID(int=((1000 if profile == "host" else 2000) + start)))

            run_ids.append(run_id)

            length = 12 if partition == "train" else 24

            for index in range(length):
                anomaly = partition != "train" and index >= 12

                timestamp = base + timedelta(minutes=start + index + 1)

                row = dict(template)

                row["window_end"] = timestamp.isoformat()
                row["ingested_at"] = (timestamp + timedelta(seconds=20)).isoformat()

                row["counts"] = json.dumps(template["counts"])
                row["cpu_pct"] = 95.0 if anomaly else 20.0 + index

                row["ram_pct"] = 85.0 if anomaly else 25.0 + index

                if profile == "host":
                    row["disk_pct"] = (
                        60.0 + (index - 12) * 2 if anomaly else 30.0 + index * 0.5
                    )

                    row["uptime_s"] = 86400.0 + timestamp.timestamp() % 3600
                else:
                    row["latency_ms"] = 500.0 if anomaly else 30.0 + index

                    row["err_pct"] = 10.0 if anomaly else 0.0

                features.append(row)

                truth.append(
                    {
                        "target_id": target,
                        "window_end": timestamp.isoformat(),
                        "run_id": run_id,
                        "label": "anomaly" if anomaly else "normal",
                        "phase": (
                            ""
                            if partition == "train"
                            else ("fault" if anomaly else "baseline")
                        ),
                        "evidence_ref": "synthetic-integration-fixture",
                    }
                )

            runs.append(
                {
                    "run_id": run_id,
                    "target_id": target,
                    "partition": partition,
                    "scenario": (
                        "healthy_variable" if partition == "train" else "cpu_pressure"
                    ),
                    "start_utc": (base + timedelta(minutes=start)).isoformat(),
                    "end_utc": (base + timedelta(minutes=start + length)).isoformat(),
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
            "run_count": len(run_ids),
            "run_ids": run_ids,
            "label_counts": dict(Counter(row["label"] for row in truth)),
            "phase_counts": dict(Counter(row["phase"] or "unphased" for row in truth)),
            "first_window": (features[0]["window_end"] if features else None),
            "last_window": (features[-1]["window_end"] if features else None),
        }

    write_csv(root / "phase_audit.csv", AUDIT_COLUMNS, [])

    total = sum(item["row_count"] for item in partitions.values())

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
            "train_end": (base + timedelta(minutes=20)).isoformat(),
            "validation_end": (base + timedelta(minutes=90)).isoformat(),
        },
        "partitions": partitions,
        "runs": runs,
        "total_rows": total,
        "source": {"feature_count": total},
        "phase_audit": {"row_count": 0},
        "exclusion_counts": {},
    }

    publish_manifest(root, manifest)

    return manifest


def make_synthetic_profile_case(tmp_path, profile, monkeypatch):
    """Exercise real loaders, training, freezing and evaluation."""
    from types import SimpleNamespace

    from ml.eval import (
        evaluate_profile_holdout,
        freeze_profile_selection,
    )
    from ml.train import prepare_profile_release

    parent = tmp_path / profile
    parent.mkdir()

    development = parent / "synthetic-development-v1"
    evaluation = parent / "synthetic-evaluation-v1"
    work = parent / "work"

    build_synthetic_profile_dataset(development, profile, heldout=False)

    evaluation_manifest = build_synthetic_profile_dataset(
        evaluation, profile, heldout=True
    )

    # Development must work without any test observations.
    (development / "test/features.csv").unlink()
    (development / "test/ground_truth.csv").unlink()
    (development / "phase_audit.csv").unlink()

    development_sha = sha256_file(development / "manifest.json")

    prepare_profile_release.run(
        SimpleNamespace(
            profile=profile,
            dataset=development,
            approved_manifest_sha256=development_sha,
            source_commit="b" * 40,
            release_id="synthetic-v1",
            output_dir=work,
        )
    )

    candidate = work / "candidate/candidate-registry.json"
    validation = work / "validation.json"
    selection = work / "development-selection.json"

    protected = (
        candidate,
        work / f"candidate/{profile}.joblib",
        work / f"candidate/{profile}.json",
        validation,
    )

    original_hashes = {path: sha256_file(path) for path in protected}

    freeze_profile_selection.run(
        SimpleNamespace(
            profile=profile,
            method="isolation_forest",
            forecast_method=("linear" if profile == "host" else None),
            reason="Synthetic integration fixture only",
            candidate=candidate,
            candidate_sha256=sha256_file(candidate),
            validation_report=validation,
            validation_report_sha256=sha256_file(validation),
            development_manifest_sha256=development_sha,
            output=selection,
        )
    )

    authorization = work / "authorization.json"

    approval = {
        "schema_version": 1,
        "status": "approved_for_independent_evaluation",
        "profile": profile,
        "approved_by": "synthetic-test-fixture",
        "evidence_ref": "pytest-only",
        "test_run_ids": (evaluation_manifest["partitions"]["test"]["run_ids"]),
        "development_manifest_sha256": development_sha,
        "evaluation_manifest_sha256": sha256_file(evaluation / "manifest.json"),
        "candidate_registry_sha256": sha256_file(candidate),
        "selection_sha256": sha256_file(selection),
        "validation_report_sha256": sha256_file(validation),
    }

    if profile == "lab_api":
        monkeypatch.setattr(
            evaluate_profile_holdout,
            "LAB_API_RESERVED_RUN_IDS_SHA256",
            evaluate_profile_holdout.reserved_inventory_sha256(
                approval["test_run_ids"]
            ),
        )

    authorization.write_text(json.dumps(approval, indent=2))

    result_path = work / "independent-test.json"

    args = SimpleNamespace(
        profile=profile,
        development=development,
        evaluation_dataset=evaluation,
        candidate=candidate,
        selection=selection,
        validation_report=validation,
        authorization=authorization,
        authorization_sha256=sha256_file(authorization),
        output=result_path,
    )

    evaluate_profile_holdout.run(args)

    report = json.loads(result_path.read_text())

    assert report["status"] == "independent_test_evaluated"
    assert report["production_approved"] is False

    assert set(report["runs"]) == set(approval["test_run_ids"])

    metrics = report["evaluation"]["anomalies"]["method_specific"]["isolation_forest"]

    assert metrics["coverage"] == 1.0
    assert metrics["tp"] + metrics["fn"] > 0
    assert metrics["tn"] + metrics["fp"] > 0

    if profile == "host":
        assert (
            report["evaluation"]["disk_forecasting"]["linear"]["forecast_metrics"][
                "evaluated"
            ]
            > 0
        )

    assert {path: sha256_file(path) for path in protected} == original_hashes

    with pytest.raises(FileExistsError):
        evaluate_profile_holdout.run(args)

    pins = {
        key: value
        for key, value in approval.items()
        if key.endswith("_sha256") or key == "test_run_ids"
    }

    pins["authorization_sha256"] = sha256_file(authorization)
    pins["test_report_sha256"] = sha256_file(result_path)

    return work, pins


@pytest.mark.parametrize("profile", ["host", "lab_api"])
def test_complete_independent_profile_pipeline(tmp_path, profile, monkeypatch):
    make_synthetic_profile_case(tmp_path, profile, monkeypatch)


def test_compose_independently_approved_profiles(tmp_path, monkeypatch):
    from copy import deepcopy

    from ml.src.model_registry import load_model_registry
    from ml.train.compose_profile_release import compose_release

    host_work, host_pins = make_synthetic_profile_case(tmp_path, "host", monkeypatch)

    lab_work, lab_pins = make_synthetic_profile_case(tmp_path, "lab_api", monkeypatch)

    approval = {
        "schema_version": 1,
        "status": "approved_for_release",
        "approved_by": "synthetic-test-fixture",
        "evidence_ref": "pytest-only",
        "profiles": {
            "host": host_pins,
            "lab_api": lab_pins,
        },
    }

    approval_path = tmp_path / "approval.json"

    approval_path.write_text(json.dumps(approval))

    output = tmp_path / "release"

    args = {
        "host_work": host_work,
        "lab_api_work": lab_work,
        "approval_path": approval_path,
        "approval_sha256": sha256_file(approval_path),
        "output": output,
    }

    assert compose_release(**args) == output

    registry = load_model_registry(output / "registry.json")

    assert set(registry.if_models) == {"host", "lab_api"}

    for profile, work in (
        ("host", host_work),
        ("lab_api", lab_work),
    ):
        original = work / f"candidate/{profile}.joblib"
        released = output / f"{profile}.joblib"

        assert sha256_file(original) == sha256_file(released)

        selection = json.loads((work / "development-selection.json").read_text())

        assert registry.if_models[profile].threshold == selection["threshold"]

        manifest = json.loads((output / f"{profile}.json").read_text())

        assert manifest["status"] == "cloudlab_validated"

        assert (
            manifest["provenance"]["dataset_manifest_sha256"]
            == selection["dataset_manifest_sha256"]
        )

    with pytest.raises(FileExistsError):
        compose_release(**args)

    invalid = deepcopy(approval)
    invalid["status"] = "pending"

    invalid_path = tmp_path / "pending.json"

    invalid_path.write_text(json.dumps(invalid))

    invalid_output = tmp_path / "pending-release"

    with pytest.raises(ValueError, match="production release approval"):
        compose_release(
            **{
                **args,
                "approval_path": invalid_path,
                "approval_sha256": sha256_file(invalid_path),
                "output": invalid_output,
            }
        )

    assert not invalid_output.exists()

    invalid = deepcopy(approval)
    del invalid["profiles"]["host"]

    missing_path = tmp_path / "missing-profile.json"

    missing_path.write_text(json.dumps(invalid))

    with pytest.raises(ValueError, match="Both approved profiles"):
        compose_release(
            **{
                **args,
                "approval_path": missing_path,
                "approval_sha256": sha256_file(missing_path),
                "output": tmp_path / "missing-release",
            }
        )

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        compose_release(
            **{
                **args,
                "approval_sha256": "0" * 64,
                "output": tmp_path / "wrong-approval",
            }
        )

    test_report = host_work / "independent-test.json"
    original_report = test_report.read_bytes()

    test_report.write_bytes(original_report + b"\n")

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        compose_release(
            **{
                **args,
                "output": tmp_path / "modified-test-release",
            }
        )

    assert not (tmp_path / "modified-test-release").exists()

    test_report.write_bytes(original_report)

    artifact = host_work / "candidate/host.joblib"
    artifact.write_bytes(artifact.read_bytes() + b"changed")

    with pytest.raises(ValueError, match="Model SHA-256 mismatch"):
        compose_release(
            **{
                **args,
                "output": tmp_path / "corrupted-release",
            }
        )

    assert not (tmp_path / "corrupted-release").exists()
