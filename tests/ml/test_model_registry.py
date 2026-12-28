import hashlib
import json
from dataclasses import replace

import joblib
import pandas as pd
import pytest
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler

from ml.src.feature_extraction import FEATURE_NAMES
from ml.src.isolation_forest import fit_isolation_forest
from ml.src.model_artifacts import FrozenModel, save_frozen_model
from ml.src.model_registry import load_model_registry


@pytest.fixture
def registry_file(tmp_path):
    provenance = {
        "dataset_version": "test-fixture-v1",
        "dataset_manifest_sha256": "a" * 64,
    }

    entries = []

    for profile, names in FEATURE_NAMES.items():
        frame = pd.DataFrame(
            {name: [float(i + j) for i in range(8)] for j, name in enumerate(names)}
        )

        bundle = FrozenModel(
            fit_isolation_forest(frame),
            0.1,
            f"if-{profile}-test-v1",
        )

        artifact = tmp_path / f"{profile}.joblib"
        manifest = tmp_path / f"{profile}.json"

        # Simulated release metadata for testing only.
        save_frozen_model(
            bundle,
            artifact,
            manifest,
            provenance=provenance,
            status="cloudlab_validated",
        )

        entries.append(
            {
                "profile": profile,
                "artifact": artifact.name,
                "manifest": manifest.name,
                "manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest(),
            }
        )

    path = tmp_path / "registry.json"

    raw = {
        "schema_version": 1,
        "mad_models": [
            {
                "target_id": "s3.host",
                "metric": "cpu_pct",
                "model_version": "mad-test-v1",
                "threshold": 3.5,
                "center": 20.0,
                "mad": 2.0,
                "n_samples": 100,
                "status": "cloudlab_validated",
                "provenance": provenance,
            }
        ],
        "isolation_forest_models": entries,
    }

    path.write_text(json.dumps(raw))

    tmp_path.chmod(0o700)

    for file in tmp_path.iterdir():
        if file.is_file():
            file.chmod(0o600)

    return path


def test_load_registry(registry_file):
    models = load_model_registry(registry_file)

    assert set(models.if_models) == {"host", "lab_api"}

    spec = models.mad_models[("s3.host", "cpu_pct")]

    assert spec.baseline.score(20) == 0
    assert spec.baseline.alert(95, threshold=spec.threshold)

    for profile, model in models.if_models.items():
        assert model.model.feature_names == FEATURE_NAMES[profile]


@pytest.mark.parametrize(
    "field,value",
    [
        ("mad", 0),
        ("threshold", float("nan")),
        ("threshold", 0),
        ("threshold", -1),
        ("model_version", ""),
        ("n_samples", True),
        ("target_id", "unknown"),
        ("status", "synthetic_provisional"),
    ],
)
def test_invalid_mad(registry_file, field, value):
    raw = json.loads(registry_file.read_text())
    raw["mad_models"][0][field] = value
    registry_file.write_text(json.dumps(raw))

    with pytest.raises(ValueError):
        load_model_registry(registry_file)


def test_reject_synthetic_if(registry_file):
    manifest = registry_file.parent / "host.json"

    raw = json.loads(manifest.read_text())
    raw["status"] = "synthetic_provisional"
    manifest.write_text(json.dumps(raw))
    _repin_host_manifest(registry_file)

    with pytest.raises(ValueError, match="validated CloudLab"):
        load_model_registry(registry_file)


def test_reject_corrupted_artifact(registry_file):
    artifact = registry_file.parent / "host.joblib"

    with artifact.open("ab") as file:
        file.write(b"corrupt")

    with pytest.raises(ValueError, match="SHA-256"):
        load_model_registry(registry_file)


def test_reject_external_path(registry_file):
    raw = json.loads(registry_file.read_text())

    raw["isolation_forest_models"][0]["artifact"] = "../host.joblib"

    registry_file.write_text(json.dumps(raw))

    with pytest.raises(ValueError, match="directory"):
        load_model_registry(registry_file)


def test_reject_missing_profile(registry_file):
    raw = json.loads(registry_file.read_text())

    raw["isolation_forest_models"].pop()
    registry_file.write_text(json.dumps(raw))

    with pytest.raises(ValueError, match="Both Isolation Forest"):
        load_model_registry(registry_file)


def test_runtime_engine_loads_real_test_artifacts(registry_file):
    from ml.src.main import CONFIG_DIR, build_runtime_engine

    engine = build_runtime_engine(
        CONFIG_DIR,
        model_registry=registry_file,
    )

    assert set(engine.if_models) == {"host", "lab_api"}

    assert ("s3.host", "cpu_pct") in engine.mad_models

    assert engine.if_models["host"].model_version == "if-host-test-v1"

    assert engine.forecast_config.horizon_s == 300


def _repin_host_manifest(registry_file):
    raw = json.loads(registry_file.read_text())
    manifest = registry_file.parent / "host.json"

    for entry in raw["isolation_forest_models"]:
        if entry["profile"] == "host":
            entry["manifest_sha256"] = hashlib.sha256(manifest.read_bytes()).hexdigest()

    registry_file.write_text(json.dumps(raw))


def _rewrite_host_model(registry_file, bundle):
    artifact = registry_file.parent / "host.joblib"
    manifest = registry_file.parent / "host.json"

    joblib.dump(bundle, artifact, compress=3)

    raw = json.loads(manifest.read_text())
    raw["sha256"] = hashlib.sha256(artifact.read_bytes()).hexdigest()
    raw["threshold"] = bundle.threshold

    manifest.write_text(json.dumps(raw))
    _repin_host_manifest(registry_file)


@pytest.mark.parametrize("step", ["forest", "scaler"])
def test_unfitted_model_rejected_at_startup(registry_file, step):
    from ml.src.main import CONFIG_DIR, build_runtime_engine

    artifact = registry_file.parent / "host.joblib"
    bundle = joblib.load(artifact)

    estimator = IsolationForest() if step == "forest" else StandardScaler()

    bundle.model.pipeline.set_params(**{step: estimator})

    _rewrite_host_model(registry_file, bundle)

    with pytest.raises(ValueError, match="Unfitted"):
        build_runtime_engine(
            CONFIG_DIR,
            model_registry=registry_file,
        )


def test_signed_if_threshold_allowed(registry_file):
    artifact = registry_file.parent / "host.joblib"
    bundle = joblib.load(artifact)

    bundle = replace(bundle, threshold=-0.05)

    _rewrite_host_model(registry_file, bundle)

    registry = load_model_registry(registry_file)

    assert registry.if_models["host"].threshold == -0.05


def test_manifest_substitution_rejected(registry_file):
    manifest = registry_file.parent / "host.json"

    raw = json.loads(manifest.read_text())
    raw["provenance"]["dataset_version"] = "substituted"
    manifest.write_text(json.dumps(raw))

    with pytest.raises(ValueError, match="Manifest SHA-256"):
        load_model_registry(registry_file)


@pytest.mark.parametrize(
    "name",
    ["registry.json", "host.json", "host.joblib", "."],
)
def test_writable_model_paths_rejected(registry_file, name):
    path = registry_file.parent / name
    original = path.stat().st_mode & 0o777

    try:
        path.chmod(original | 0o020)

        with pytest.raises(ValueError, match="world-writable"):
            load_model_registry(registry_file)
    finally:
        path.chmod(original)
