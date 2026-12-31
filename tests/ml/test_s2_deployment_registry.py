"""Reuse M3's real frozen-model fixture to check the M1 deployment boundary."""

import hashlib
import json

from infra.ansible.files import ml_worker_release as deployment
from ml.src.main import CONFIG_DIR, build_runtime_engine
from ml.src.model_registry import load_model_registry

pytest_plugins = ("test_model_registry",)


def test_deployment_approved_bundle_is_accepted_by_real_m3_loader(registry_file):
    root = registry_file.parent
    # Fixture approvals exercise format/identity only, never scientific approval.
    for name, value in (
        (
            "approval.json",
            {
                "status": "approved_for_release",
                "approved_by": "test",
                "evidence_ref": "test",
            },
        ),
        ("selection.json", {}),
        ("validation.json", {}),
        ("test.json", {}),
    ):
        (root / name).write_text(json.dumps(value))
    registry = json.loads(registry_file.read_text())
    registry["status"] = "cloudlab_validated"
    registry["provenance"] = {
        key: deployment.digest(root / name)
        for name, key in (
            ("approval.json", "approval_sha256"),
            ("selection.json", "selection_sha256"),
            ("validation.json", "validation_report_sha256"),
            ("test.json", "test_report_sha256"),
        )
    }
    registry["provenance"].update(
        source_commit="b" * 40,
        baseline_config_sha256=deployment.digest(CONFIG_DIR / "baselines.json"),
        forecast_config_sha256=deployment.digest(CONFIG_DIR / "forecast.json"),
    )
    for entry in registry["mad_models"]:
        entry["provenance"].update(registry["provenance"])
    for entry in registry["isolation_forest_models"]:
        manifest_path = root / entry["manifest"]
        model_manifest = json.loads(manifest_path.read_text())
        model_manifest["provenance"].update(registry["provenance"])
        manifest_path.write_text(json.dumps(model_manifest))
        entry["manifest_sha256"] = deployment.digest(manifest_path)
    registry_file.write_text(json.dumps(registry))
    files = {p.name: deployment.digest(p) for p in root.iterdir() if p.is_file()}
    manifest = {
        "schema_version": 1,
        "status": "approved_for_deployment",
        "release_id": "fixture-only",
        "approved_by": "test",
        "evidence_ref": "test",
        "image": "ghcr.io/aliiios/aiops-ml@sha256:" + "a" * 64,
        "source_commit": "b" * 40,
        "ca_sha256": "c" * 64,
        "registry_sha256": hashlib.sha256(registry_file.read_bytes()).hexdigest(),
        "files_sha256": files,
    }
    deployment.bundle(root, manifest)
    loaded = load_model_registry(registry_file)
    assert set(loaded.if_models) == {"host", "lab_api"}

    build_runtime_engine(CONFIG_DIR, model_registry=registry_file)
