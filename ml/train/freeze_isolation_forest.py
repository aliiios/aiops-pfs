import argparse
import hashlib
from dataclasses import asdict
from pathlib import Path

from ml.eval.calibrate_isolation_forest import calibrate_fixture
from ml.eval.synthetic_fixture import build_synthetic_fixture
from ml.src.model_artifacts import (
    FrozenModel,
    load_verified_model,
    save_frozen_model,
)
from ml.train.train_isolation_forest import (
    fit_fixture_model,
    select_healthy_training,
)


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--source-commit",
        required=True,
    )

    args = parser.parse_args()

    seed = 42
    model_version = "if-synthetic-v1"

    data = build_synthetic_fixture(seed=seed)

    model = fit_fixture_model(data, seed=seed)

    calibration = calibrate_fixture(data, model)

    bundle = FrozenModel(
        model=model,
        threshold=calibration.threshold,
        model_version=model_version,
    )

    artifact_path = Path(f"ml/models/artifacts/{model_version}.joblib")

    manifest_path = Path(f"ml/models/manifests/{model_version}.json")

    healthy = select_healthy_training(data)

    training_hash = hashlib.sha256(
        healthy.to_csv(
            index=False,
            float_format="%.17g",
        ).encode("utf-8")
    ).hexdigest()

    manifest = save_frozen_model(
        bundle,
        artifact_path,
        manifest_path,
        provenance={
            "dataset": "synthetic-fixture",
            "random_seed": seed,
            "source_commit": args.source_commit,
            "healthy_training_windows": len(healthy),
            "validation_windows": 60,
            "training_data_sha256": training_hash,
            "validation_metrics": asdict(calibration.metrics),
            "n_estimators": 100,
            "contamination": "auto",
        },
    )

    loaded = load_verified_model(
        artifact_path,
        manifest_path,
    )

    print("MODEL SAVED AND VERIFIED")
    print("Version:", loaded.model_version)
    print("Threshold:", loaded.threshold)
    print("Features:", loaded.model.feature_names)
    print("SHA-256:", manifest["sha256"])
    print("Artifact:", artifact_path)
    print("Manifest:", manifest_path)


if __name__ == "__main__":
    main()
