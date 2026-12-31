import argparse
import hashlib
import json
import re
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from ml.src.config import load_baseline_config
from ml.src.dataset_validation import (
    load_verified_dataset,
    load_verified_development_dataset,
)
from ml.src.model_artifacts import (
    FrozenModel,
    file_sha256,
    load_verified_model,
    save_frozen_model,
)
from ml.train.cloudlab_calibration import calibrate_cloudlab_models
from ml.train.cloudlab_training import fit_cloudlab_training

HEALTHY_SCENARIOS = {"healthy_variable", "healthy_low_extended"}

CONFIG_PATH = Path(__file__).resolve().parents[1] / "configs" / "baselines.json"


def load_approved_dataset(root, expected_sha256, *, development_only=False):
    """Require the explicitly approved dataset fingerprint."""
    manifest_bytes = (root / "manifest.json").read_bytes()

    if hashlib.sha256(manifest_bytes).hexdigest() != expected_sha256:
        raise ValueError("Approved dataset manifest SHA-256 mismatch")

    manifest = json.loads(manifest_bytes)
    dataset = (
        load_verified_development_dataset(root, expected_sha256)
        if development_only
        else load_verified_dataset(root)
    )

    if dataset.manifest_sha256 != expected_sha256:
        raise ValueError("Dataset manifest changed during validation")

    scenarios = {run["run_id"]: run["scenario"] for run in manifest["runs"]}

    for example in dataset.partitions["train"]:
        if scenarios.get(example.run_id) not in HEALTHY_SCENARIOS:
            raise ValueError("Unapproved training scenario")

    return dataset


def metrics_report(result):
    metrics = result.metrics

    return {
        "threshold": result.threshold,
        **asdict(metrics),
        "precision": metrics.precision,
        "recall": metrics.recall,
        "f1": metrics.f1,
        "coverage": metrics.coverage,
    }


def publish_candidate(
    output,
    release_id,
    fitted,
    calibrated,
    provenance,
):
    """Publish candidate artifacts without granting release approval."""
    if output.exists() or output.is_symlink():
        raise FileExistsError("Candidate output already exists")

    if not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9._-]{0,47}", release_id):
        raise ValueError("Invalid release identifier")

    with TemporaryDirectory(
        prefix=".ml-candidate-",
        dir=output.parent,
    ) as directory:
        stage = Path(directory) / "release"
        stage.mkdir(mode=0o700)

        registry = {
            "schema_version": 1,
            "status": "cloudlab_candidate",
            "provenance": provenance,
            "mad_models": [],
            "isolation_forest_models": [],
            "validation": {
                "isolation_forest": {},
                "mad": {},
            },
        }

        for profile, model in sorted(fitted.if_models.items()):
            calibration = calibrated.if_thresholds[profile]

            bundle = FrozenModel(
                model=model,
                threshold=calibration.threshold,
                model_version=f"if-{profile}-{release_id}",
            )

            artifact = stage / f"{profile}.joblib"
            manifest = stage / f"{profile}.json"

            save_frozen_model(
                bundle,
                artifact,
                manifest,
                status="cloudlab_candidate",
                provenance=provenance,
            )

            load_verified_model(artifact, manifest)

            registry["isolation_forest_models"].append(
                {
                    "profile": profile,
                    "artifact": artifact.name,
                    "manifest": manifest.name,
                    "manifest_sha256": file_sha256(manifest),
                }
            )

            registry["validation"]["isolation_forest"][profile] = metrics_report(
                calibration
            )

        for (target, metric), baseline in sorted(fitted.mad_baselines.items()):
            calibration = calibrated.mad_thresholds.get(target)

            if calibration is None:
                continue

            registry["mad_models"].append(
                {
                    "target_id": target,
                    "metric": metric,
                    "model_version": f"mad-{target}-{metric}-{release_id}",
                    "threshold": calibration.threshold,
                    **asdict(baseline),
                    "status": "cloudlab_candidate",
                    "provenance": provenance,
                }
            )

            registry["validation"]["mad"][target] = metrics_report(calibration)

        registry["unavailable_mad"] = {
            "fitting": {
                f"{target}:{metric}": reason
                for (target, metric), reason in fitted.unavailable_mad.items()
            },
            "calibration": calibrated.unavailable_mad,
        }

        registry_path = stage / "candidate-registry.json"

        registry_path.write_text(json.dumps(registry, indent=2, allow_nan=False) + "\n")

        for path in stage.iterdir():
            path.chmod(0o600)

        if output.exists() or output.is_symlink():
            raise FileExistsError("Candidate output already exists")

        stage.rename(output)

    return output


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--approved-manifest-sha256", required=True)
    parser.add_argument("--release-id", required=True)
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)

    args = parser.parse_args()

    if not re.fullmatch("[a-f0-9]{40}", args.source_commit):
        parser.error("A full Git commit SHA is required")

    dataset = load_approved_dataset(
        args.dataset,
        args.approved_manifest_sha256,
        development_only=True,
    )

    train = dataset.partitions["train"]
    validation = dataset.partitions["validation"]

    config = load_baseline_config(CONFIG_PATH)

    fitted = fit_cloudlab_training(
        train,
        random_seed=config.random_seed,
        min_samples=config.mad_min_train_samples,
    )

    calibrated = calibrate_cloudlab_models(
        fitted,
        validation,
    )

    provenance = {
        "dataset_version": dataset.version,
        "dataset_manifest_sha256": dataset.manifest_sha256,
        "source_commit": args.source_commit,
        "random_seed": config.random_seed,
        "baseline_config_sha256": file_sha256(CONFIG_PATH),
        "forecast_config_sha256": file_sha256(CONFIG_PATH.with_name("forecast.json")),
        "training_windows": len(train),
        "validation_windows": len(validation),
        "training_runs": sorted({item.run_id for item in train}),
        "validation_runs": sorted({item.run_id for item in validation}),
    }

    output = publish_candidate(
        args.output_dir,
        args.release_id,
        fitted,
        calibrated,
        provenance,
    )

    print("Candidate artifacts saved:", output)
    print("Scientific test evaluation still required.")
    print("Not approved for production deployment.")


if __name__ == "__main__":
    main()
