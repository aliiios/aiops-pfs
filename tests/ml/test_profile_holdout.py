from copy import deepcopy

import pytest

from ml.eval.profile_holdout import verify_holdout_metadata


@pytest.fixture
def manifests():
    policy = {
        "method": "chronological_by_run",
        "training_labels": ["normal"],
        "phased_runs": "evaluation_only",
        "history_s": 360,
        "forecast_horizon_s": 300,
        "embargo_s": 660,
        "train_end": "2026-12-20T10:00:00Z",
        "validation_end": "2026-12-20T12:00:00Z",
    }

    def run(run_id, partition, start, end, scenario):
        return {
            "run_id": run_id,
            "target_id": "s3.lab-api",
            "partition": partition,
            "start_utc": start,
            "end_utc": end,
            "scenario": scenario,
        }

    development = {
        "manifest_version": 2,
        "feature_schema_version": 1,
        "dataset_version": "development-fixture",
        "format": {"type": "csv"},
        "split_policy": policy,
        "files": {
            f"{partition}/{name}": {
                "sha256": "a" * 64,
                "size_bytes": 100,
            }
            for partition in ("train", "validation")
            for name in ("features.csv", "ground_truth.csv")
        },
        "partitions": {
            "train": {"run_ids": ["train"]},
            "validation": {"run_ids": ["validation"]},
            "test": {
                "run_ids": [],
                "row_count": 0,
                "run_count": 0,
            },
        },
        "runs": [
            run(
                "train",
                "train",
                "2026-12-20T09:00:00Z",
                "2026-12-20T09:30:00Z",
                "healthy_variable",
            ),
            run(
                "validation",
                "validation",
                "2026-12-20T11:00:00Z",
                "2026-12-20T11:30:00Z",
                "cpu_pressure",
            ),
        ],
    }

    evaluation = deepcopy(development)
    evaluation["dataset_version"] = "evaluation-fixture"

    evaluation["partitions"]["test"] = {
        "run_ids": ["test"],
        "run_count": 1,
        "row_count": 2,
        "label_counts": {"normal": 1, "anomaly": 1},
    }

    evaluation["runs"].append(
        run(
            "test",
            "test",
            "2026-12-20T13:00:00Z",
            "2026-12-20T13:30:00Z",
            "ram_pressure",
        )
    )

    return development, evaluation


def verify(development, evaluation, run_ids=None):
    return verify_holdout_metadata(
        development,
        evaluation,
        profile="lab_api",
        approved_run_ids=["test"] if run_ids is None else run_ids,
    )


def test_accepts_unchanged_development(manifests):
    assert verify(*manifests) == ("test",)


@pytest.mark.parametrize("partition", ["train", "validation"])
def test_rejects_changed_development_file(manifests, partition):
    development, evaluation = manifests

    evaluation["files"][f"{partition}/features.csv"]["sha256"] = "b" * 64

    with pytest.raises(ValueError, match="Development file changed"):
        verify(development, evaluation)


def test_rejects_changed_split_policy(manifests):
    development, evaluation = manifests
    evaluation["split_policy"]["embargo_s"] = 600

    with pytest.raises(ValueError, match="Dataset policy changed"):
        verify(development, evaluation)


def test_rejects_unauthorized_test_runs(manifests):
    with pytest.raises(ValueError, match="Unauthorized held-out"):
        verify(*manifests, run_ids=["unapproved"])


def test_rejects_modified_run_metadata(manifests):
    development, evaluation = manifests
    evaluation["runs"][0]["scenario"] = "different"

    with pytest.raises(ValueError, match="Development run metadata"):
        verify(development, evaluation)


def test_rejects_missing_anomaly_class(manifests):
    development, evaluation = manifests

    evaluation["partitions"]["test"]["label_counts"] = {"normal": 2}

    with pytest.raises(ValueError, match="Both test classes"):
        verify(development, evaluation)


@pytest.mark.parametrize("substitute", [False, True])
def test_independent_evaluator_load_order(
    manifests,
    tmp_path,
    monkeypatch,
    substitute,
):
    import json
    from types import SimpleNamespace
    from uuid import UUID

    from ml.eval import evaluate_profile_holdout as evaluator
    from ml.src.model_artifacts import file_sha256

    development, evaluation = manifests

    test_run = evaluation["runs"].pop()

    reserved = [str(UUID(int=i)) for i in range(1, 5)]

    monkeypatch.setattr(
        evaluator,
        "LAB_API_RESERVED_RUN_IDS_SHA256",
        evaluator.reserved_inventory_sha256(reserved),
    )

    if substitute:
        reserved = [str(UUID(int=i)) for i in range(101, 105)]

    for run_id in reserved:
        evaluation["runs"].append({**test_run, "run_id": run_id})

    evaluation["partitions"]["test"] = {
        "run_ids": reserved,
        "run_count": 4,
        "row_count": 8,
        "label_counts": {"normal": 4, "anomaly": 4},
    }

    original_root = tmp_path / "development"
    expanded_root = tmp_path / "evaluation"

    original_root.mkdir()
    expanded_root.mkdir()

    original_manifest = original_root / "manifest.json"
    expanded_manifest = expanded_root / "manifest.json"

    original_manifest.write_text(json.dumps(development))
    expanded_manifest.write_text(json.dumps(evaluation))

    approval = {
        "schema_version": 1,
        "status": "approved_for_independent_evaluation",
        "profile": "lab_api",
        "approved_by": "synthetic-fixture",
        "evidence_ref": "synthetic-integration-test",
        "test_run_ids": reserved,
        "development_manifest_sha256": file_sha256(original_manifest),
        "evaluation_manifest_sha256": file_sha256(expanded_manifest),
        "candidate_registry_sha256": "a" * 64,
        "selection_sha256": "b" * 64,
        "validation_report_sha256": "c" * 64,
    }

    authorization = tmp_path / "authorization.json"

    authorization.write_text(json.dumps(approval))

    args = SimpleNamespace(
        profile="lab_api",
        development=original_root,
        evaluation_dataset=expanded_root,
        authorization=authorization,
        authorization_sha256=file_sha256(authorization),
        output=tmp_path / "test-report.json",
    )

    if substitute:

        def forbidden(*args, **kwargs):
            pytest.fail("Dataset access must not occur")

        monkeypatch.setattr(
            evaluator,
            "load_approved_dataset",
            forbidden,
        )

        with pytest.raises(
            ValueError,
            match="Reserved lab_api inventory fingerprint mismatch",
        ):
            evaluator.run(args)

        assert not args.output.exists()
        return

    provenance = {"dataset_version": development["dataset_version"]}

    monkeypatch.setattr(
        evaluator,
        "verify_candidate_and_selection",
        lambda *_: (
            object(),
            provenance,
            {"selected_method": "isolation_forest"},
            object(),
            object(),
        ),
    )

    def example(run_id, label):
        return SimpleNamespace(
            run_id=run_id,
            label=label,
            window=SimpleNamespace(
                profile="lab_api",
                quality="valid",
            ),
        )

    dev = SimpleNamespace(
        partitions={
            "train": (example("train", "normal"),),
            "validation": (example("validation", "normal"),),
        }
    )

    test_examples = tuple(
        example(run_id, label) for run_id in reserved for label in ("normal", "anomaly")
    )

    calls = []

    def loader(root, digest, *, development_only=False):
        calls.append((root, development_only))

        if development_only:
            return dev

        assert calls == [
            (original_root, True),
            (expanded_root, True),
            (expanded_root, False),
        ]

        return SimpleNamespace(partitions={"test": test_examples})

    monkeypatch.setattr(
        evaluator,
        "load_approved_dataset",
        loader,
    )

    def evaluate(examples, *_, partition, scenarios):
        assert partition == "test"
        assert examples == test_examples
        return {"synthetic_test": True}

    monkeypatch.setattr(
        evaluator,
        "evaluate_partition",
        evaluate,
    )

    evaluator.run(args)

    report = json.loads(args.output.read_text())

    assert report["partition"] == "test"
    assert report["production_approved"] is False
    assert report["runs"] == sorted(reserved)
    assert report["evaluation"] == {"synthetic_test": True}

    assert len(calls) == 3
