import json

import pandas as pd
import pytest

from ml.eval.calibrate_isolation_forest import calibrate_fixture
from ml.eval.synthetic_fixture import build_synthetic_fixture
from ml.src.model_artifacts import (
    FrozenModel,
    load_verified_model,
    save_frozen_model,
)
from ml.train.train_isolation_forest import fit_fixture_model


@pytest.fixture
def saved_model(tmp_path):
    data = build_synthetic_fixture()

    model = fit_fixture_model(data)

    calibration = calibrate_fixture(data, model)

    bundle = FrozenModel(
        model=model,
        threshold=calibration.threshold,
        model_version="if-test",
    )

    artifact = tmp_path / "model.joblib"
    manifest = tmp_path / "manifest.json"

    save_frozen_model(
        bundle,
        artifact,
        manifest,
        provenance={"dataset": "synthetic"},
    )

    return bundle, artifact, manifest


def test_model_round_trip(saved_model):
    original, artifact, manifest = saved_model

    loaded = load_verified_model(
        artifact,
        manifest,
    )

    probe = pd.DataFrame(
        {
            "cpu_pct": [25.0, 95.0],
            "disk_pct": [45.0, 90.0],
        }
    )

    assert loaded.threshold == original.threshold
    assert loaded.model_version == original.model_version

    assert original.model.score_windows(
        probe, quality_ok=[True, True]
    ) == loaded.model.score_windows(probe, quality_ok=[True, True])


def test_corrupted_artifact_rejected(saved_model):
    _, artifact, manifest = saved_model

    with artifact.open("ab") as file:
        file.write(b"corruption")

    with pytest.raises(ValueError, match="SHA-256"):
        load_verified_model(artifact, manifest)


def test_incompatible_runtime_rejected(saved_model):
    _, artifact, manifest = saved_model

    metadata = json.loads(manifest.read_text())
    metadata["runtime"]["scikit-learn"] = "0.0.0"

    manifest.write_text(json.dumps(metadata))

    with pytest.raises(ValueError, match="runtime"):
        load_verified_model(artifact, manifest)


def test_threshold_mismatch_rejected(saved_model):
    _, artifact, manifest = saved_model

    metadata = json.loads(manifest.read_text())
    metadata["threshold"] += 1.0

    manifest.write_text(json.dumps(metadata))

    with pytest.raises(ValueError, match="threshold"):
        load_verified_model(artifact, manifest)


def test_existing_version_not_overwritten(saved_model):
    bundle, artifact, manifest = saved_model

    with pytest.raises(FileExistsError):
        save_frozen_model(
            bundle,
            artifact,
            manifest,
            provenance={},
        )
