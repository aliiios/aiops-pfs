"""M1 deployment accepts #125's actual independently composed profile release.

Only synthetic models/reports/approvals are used; no real held-out data is read.
The scientific composer, frozen-selection verifier and runtime loader are real.
"""

import json
import subprocess
import sys
from dataclasses import replace
from types import SimpleNamespace
from uuid import UUID

import pytest

from infra.ansible.files import ml_worker_release as deployment
from ml.eval import evaluate_profile_holdout as evaluator
from ml.eval.freeze_profile_selection import run as freeze_selection
from ml.src.main import CONFIG_DIR, build_runtime_engine
from ml.src.model_registry import load_model_registry
from ml.train.cloudlab_calibration import calibrate_cloudlab_models
from ml.train.cloudlab_training import fit_cloudlab_training
from ml.train.compose_profile_release import compose_release
from ml.train.prepare_cloudlab_release import publish_candidate

pytest_plugins = ("test_cloudlab_training",)


def write(path, value):
    path.write_text(json.dumps(value, sort_keys=True) + "\n")
    return deployment.digest(path)


def deployment_manifest(root):
    return {
        "schema_version": 1,
        "status": "approved_for_deployment",
        "release_id": "fixture-only",
        "approved_by": "synthetic fixture, not a release approval",
        "evidence_ref": "unit test only",
        "image": "ghcr.io/aliiios/aiops-ml@sha256:" + "a" * 64,
        # Worker build and the two training commits are separately pinned.
        "source_commit": "d" * 40,
        "ca_sha256": "c" * 64,
        "registry_sha256": deployment.digest(root / "registry.json"),
        "files_sha256": {p.name: deployment.digest(p) for p in root.iterdir()},
    }


@pytest.fixture
def combined_release(training, validation, tmp_path, monkeypatch):
    tmp_path.chmod(0o700)
    # Match M3's isolated evaluator fixtures: synthetic inventory and commitment,
    # with the actual UUID/fingerprint checks intact. Never read real holdout data.
    reserved = [str(UUID(int=i)) for i in range(1, 5)]
    monkeypatch.setattr(
        evaluator,
        "LAB_API_RESERVED_RUN_IDS_SHA256",
        evaluator.reserved_inventory_sha256(reserved),
    )
    approvals = {}
    for index, profile in enumerate(("host", "lab_api")):
        work = tmp_path / profile
        work.mkdir(mode=0o700)
        train = tuple(
            replace(e, run_id=profile + "-train")
            for e in training
            if e.window.profile == profile
        )
        valid = tuple(
            replace(e, run_id=profile + "-validation")
            for e in validation
            if e.window.profile == profile
        )
        provenance = {
            "profile": profile,
            "development_only": True,
            "dataset_version": profile + "-synthetic-development",
            "dataset_manifest_sha256": str(index + 1) * 64,
            "source_commit": ("b" if index == 0 else "c") * 40,
            "training_runs": [profile + "-train"],
            "validation_runs": [profile + "-validation"],
            "baseline_config_sha256": deployment.digest(CONFIG_DIR / "baselines.json"),
            "forecast_config_sha256": deployment.digest(CONFIG_DIR / "forecast.json"),
        }
        fitted = fit_cloudlab_training(train, development_profile=profile)
        calibrated = calibrate_cloudlab_models(fitted, valid)
        publish_candidate(
            work / "candidate", profile + "-fixture", fitted, calibrated, provenance
        )
        candidate = work / "candidate/candidate-registry.json"
        # Synthetic evidence exercises composition, never a scientific claim.
        evaluation = {
            "anomalies": {
                "method_specific": {
                    "isolation_forest": {
                        "coverage": 1.0,
                        "tp": 1,
                        "fn": 0,
                        "tn": 1,
                        "fp": 0,
                    }
                }
            },
        }
        if profile == "host":
            evaluation["disk_forecasting"] = {
                "linear": {"forecast_metrics": {"evaluated": 1}}
            }
        validation_sha = write(
            work / "validation.json",
            {
                "status": "development_only",
                "partition": "validation",
                "provenance": provenance,
                "evaluation": evaluation,
            },
        )
        selection_path = work / "development-selection.json"
        freeze_selection(
            SimpleNamespace(
                profile=profile,
                candidate=candidate,
                candidate_sha256=deployment.digest(candidate),
                validation_report=work / "validation.json",
                validation_report_sha256=validation_sha,
                development_manifest_sha256=provenance["dataset_manifest_sha256"],
                method="isolation_forest",
                forecast_method="linear" if profile == "host" else None,
                reason="synthetic fixture only",
                output=selection_path,
            )
        )
        identities = {
            "candidate_registry_sha256": deployment.digest(candidate),
            "development_manifest_sha256": provenance["dataset_manifest_sha256"],
            "evaluation_manifest_sha256": str(index + 3) * 64,
            "selection_sha256": deployment.digest(selection_path),
            "validation_report_sha256": validation_sha,
        }
        runs = (
            reserved
            if profile == "lab_api"
            else [profile + "-test-" + str(i) for i in range(4)]
        )
        authorization = {
            "schema_version": 1,
            "status": "approved_for_independent_evaluation",
            "profile": profile,
            "approved_by": "synthetic fixture",
            "evidence_ref": "test only",
            "test_run_ids": runs,
            **identities,
        }
        authorization_sha = write(work / "authorization.json", authorization)
        test_sha = write(
            work / "independent-test.json",
            {
                "schema_version": 1,
                "status": "independent_test_evaluated",
                "production_approved": False,
                "partition": "test",
                "profile": profile,
                "provenance": provenance,
                "authorization_sha256": authorization_sha,
                "authorization_evidence_ref": "test only",
                "selected_method": "isolation_forest",
                "selected_forecast_method": "linear" if profile == "host" else None,
                "runs": sorted(runs),
                "evaluation": evaluation,
                **identities,
            },
        )
        approvals[profile] = {
            **identities,
            "authorization_sha256": authorization_sha,
            "test_report_sha256": test_sha,
            "test_run_ids": runs,
        }
    approval_path = tmp_path / "approval.json"
    approval_sha = write(
        approval_path,
        {
            "schema_version": 1,
            "status": "approved_for_release",
            "approved_by": "synthetic fixture",
            "evidence_ref": "test only",
            "profiles": approvals,
        },
    )
    output = tmp_path / "combined-release"
    compose_release(
        host_work=tmp_path / "host",
        lab_api_work=tmp_path / "lab_api",
        approval_path=approval_path,
        approval_sha256=approval_sha,
        output=output,
    )
    return output


@pytest.mark.parametrize("canonical", [False, True])
def test_actual_composer_rejects_substituted_reserved_inventory(
    combined_release, canonical
):
    work = combined_release.parent
    path = work / "lab_api/authorization.json"
    authorization = json.loads(path.read_text())
    runs = (
        [str(UUID(int=i)) for i in range(101, 105)]
        if canonical
        else ["unreserved-" + str(i) for i in range(4)]
    )
    authorization["test_run_ids"] = runs
    authorization_sha = write(path, authorization)
    approval_path = work / "approval.json"
    approval = json.loads(approval_path.read_text())
    approval["profiles"]["lab_api"].update(
        authorization_sha256=authorization_sha, test_run_ids=runs
    )
    approval_sha = write(approval_path, approval)
    output = work / "rejected-release"
    message = (
        "Reserved lab_api inventory fingerprint mismatch"
        if canonical
        else "Invalid reserved lab_api UUID inventory"
    )
    with pytest.raises(ValueError, match=message):
        compose_release(
            host_work=work / "host",
            lab_api_work=work / "lab_api",
            approval_path=approval_path,
            approval_sha256=approval_sha,
            output=output,
        )
    assert not output.exists()


def test_actual_composer_bundle_and_separate_provenance_load_in_runtime(
    combined_release,
):
    root = combined_release
    manifest = deployment_manifest(root)
    deployment.bundle(root, manifest)
    registry = json.loads((root / "registry.json").read_text())
    profiles = registry["provenance"]["profiles"]
    assert "source_commit" not in registry["provenance"]
    assert profiles["host"]["source_commit"] != profiles["lab_api"]["source_commit"]
    assert all(
        p["source_commit"] != manifest["source_commit"] for p in profiles.values()
    )
    assert not (root / "selection.json").exists()
    assert (root / "host-selection.json").exists() and (
        root / "lab_api-selection.json"
    ).exists()
    assert set(load_model_registry(root / "registry.json").if_models) == {
        "host",
        "lab_api",
    }
    build_runtime_engine(CONFIG_DIR, model_registry=root / "registry.json")


@pytest.mark.parametrize("profile", ["host", "lab_api"])
@pytest.mark.parametrize(
    "evidence", ["selection.json", "validation.json", "test.json", "authorization.json"]
)
def test_independent_evidence_tampering_rejected_even_with_reapproved_inventory(
    combined_release,
    profile,
    evidence,
):
    (combined_release / (profile + "-" + evidence)).write_text("{}\n")
    # Repinning the deployment inventory cannot bypass the scientific approval.
    with pytest.raises(ValueError, match="Profile evidence hash mismatch"):
        deployment.bundle(combined_release, deployment_manifest(combined_release))


@pytest.mark.parametrize("profile", ["host", "lab_api"])
def test_missing_profile_evidence_cannot_be_staged(combined_release, profile):
    (combined_release / (profile + "-authorization.json")).unlink()
    with pytest.raises((ValueError, OSError)):
        deployment.bundle(combined_release, deployment_manifest(combined_release))


def test_profile_selection_provenance_must_match_frozen_evidence(combined_release):
    path = combined_release / "registry.json"
    registry = json.loads(path.read_text())
    registry["provenance"]["profiles"]["lab_api"]["selected_method"] = "static"
    write(path, registry)
    with pytest.raises(ValueError, match="Profile selected method mismatch"):
        deployment.bundle(combined_release, deployment_manifest(combined_release))


@pytest.mark.parametrize("missing", ["lab_api", "profiles"])
def test_incomplete_combined_registry_cannot_fall_back_to_legacy(
    combined_release, missing
):
    path = combined_release / "registry.json"
    registry = json.loads(path.read_text())
    if missing == "profiles":
        del registry["provenance"]["profiles"]
    else:
        del registry["provenance"]["profiles"][missing]
    write(path, registry)
    with pytest.raises(ValueError, match="Both independently approved profiles"):
        deployment.bundle(combined_release, deployment_manifest(combined_release))


def test_cross_profile_model_provenance_rejected_with_matching_file_checksums(
    combined_release,
):
    path = combined_release / "registry.json"
    registry = json.loads(path.read_text())
    model_path = combined_release / "host.json"
    model = json.loads(model_path.read_text())
    model["provenance"] = registry["provenance"]["profiles"]["lab_api"]
    registry["isolation_forest_models"][0]["manifest_sha256"] = write(model_path, model)
    write(path, registry)
    with pytest.raises(ValueError, match="Combined model provenance mismatch"):
        deployment.bundle(combined_release, deployment_manifest(combined_release))


def test_both_profile_configurations_checked_inside_approved_image(
    combined_release, monkeypatch
):
    manifest = deployment_manifest(combined_release)
    inspected = {
        "RepoDigests": [manifest["image"]],
        "Config": {
            "User": "10001:10001",
            "Entrypoint": ["python", "-m", "ml.src.main"],
            "Labels": {
                "org.opencontainers.image.source": "https://github.com/aliiios/aiops-pfs",
                "org.opencontainers.image.revision": manifest["source_commit"],
            },
        },
    }

    def command(*args, **kwargs):
        if args[:3] == ("docker", "image", "inspect"):
            return json.dumps([inspected])
        assert args[:2] == ("docker", "run")
        script = (
            args[-1]
            .replace("/run/aiops-models", str(combined_release))
            .replace("/app/ml/configs", str(CONFIG_DIR))
        )
        subprocess.run(
            [sys.executable, "-B", "-c", script], check=True, capture_output=True
        )
        return ""

    monkeypatch.setattr(deployment, "command", command)
    deployment.image_check(manifest, combined_release, pull=False)
    path = combined_release / "registry.json"
    registry = json.loads(path.read_text())
    registry["provenance"]["profiles"]["lab_api"]["forecast_config_sha256"] = "f" * 64
    write(path, registry)
    with pytest.raises(subprocess.CalledProcessError):
        deployment.image_check(manifest, combined_release, pull=False)
