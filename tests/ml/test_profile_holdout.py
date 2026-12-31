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
