"""Prepare one qualified ML profile without accessing held-out data."""

import argparse
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from ml.eval.cloudlab_eda import development_eda
from ml.eval.evaluate_cloudlab_release import evaluate_partition
from ml.src.config import load_baseline_config
from ml.src.forecasting import load_forecast_config
from ml.src.model_artifacts import file_sha256
from ml.src.model_registry import load_evaluation_candidate
from ml.train.cloudlab_calibration import calibrate_cloudlab_models
from ml.train.cloudlab_training import fit_cloudlab_training
from ml.train.prepare_cloudlab_release import (
    load_approved_dataset,
    publish_candidate,
)
from ml.train.release_approval import read_pinned_json

CONFIG_DIR = Path(__file__).resolve().parents[1] / "configs"


def run(args):
    if args.profile not in {"host", "lab_api"}:
        raise ValueError("Unsupported profile")

    if not re.fullmatch(r"[a-f0-9]{40}", args.source_commit):
        raise ValueError("Full Git commit SHA required")

    output = args.output_dir

    if output.exists() or output.is_symlink():
        raise FileExistsError("Development output already exists")

    manifest = read_pinned_json(
        args.dataset / "manifest.json",
        args.approved_manifest_sha256,
    )

    test = manifest["partitions"]["test"]

    if test["row_count"] != 0 or test["run_count"] != 0 or test["run_ids"]:
        raise ValueError("Development-only dataset required")

    dataset = load_approved_dataset(
        args.dataset,
        args.approved_manifest_sha256,
        development_only=True,
    )

    if set(dataset.partitions) != {"train", "validation"}:
        raise ValueError("Unexpected development partitions")

    if (
        dataset.version != manifest["dataset_version"]
        or dataset.manifest_sha256 != args.approved_manifest_sha256
    ):
        raise ValueError("Dataset identity mismatch")

    train = dataset.partitions["train"]
    validation = dataset.partitions["validation"]

    if not train or not validation:
        raise ValueError("Non-empty development partitions required")

    if any(item.window.profile != args.profile for item in (*train, *validation)):
        raise ValueError("Unexpected development profile")

    baseline_path = CONFIG_DIR / "baselines.json"
    forecast_path = CONFIG_DIR / "forecast.json"

    baseline = load_baseline_config(baseline_path)
    forecast = load_forecast_config(forecast_path)

    fitted = fit_cloudlab_training(
        train,
        random_seed=baseline.random_seed,
        min_samples=baseline.mad_min_train_samples,
        development_profile=args.profile,
    )

    calibrated = calibrate_cloudlab_models(
        fitted,
        validation,
    )

    provenance = {
        "dataset_version": dataset.version,
        "dataset_manifest_sha256": dataset.manifest_sha256,
        "source_commit": args.source_commit,
        "development_only": True,
        "profile": args.profile,
        "random_seed": baseline.random_seed,
        "training_windows": len(train),
        "validation_windows": len(validation),
        "training_runs": sorted({item.run_id for item in train}),
        "validation_runs": sorted({item.run_id for item in validation}),
        "baseline_config_sha256": file_sha256(baseline_path),
        "forecast_config_sha256": file_sha256(forecast_path),
    }

    scenarios = {item["run_id"]: item["scenario"] for item in manifest["runs"]}

    with TemporaryDirectory(
        prefix=".profile-development-",
        dir=output.parent,
    ) as temporary:
        stage = Path(temporary) / "development"
        stage.mkdir(mode=0o700)

        publish_candidate(
            stage / "candidate",
            args.release_id,
            fitted,
            calibrated,
            provenance,
        )

        candidate = stage / "candidate/candidate-registry.json"

        registry, loaded_provenance = load_evaluation_candidate(
            candidate,
            file_sha256(candidate),
            profile=args.profile,
        )

        if loaded_provenance != provenance:
            raise ValueError("Candidate provenance mismatch")

        evaluation = evaluate_partition(
            validation,
            registry,
            baseline,
            forecast,
            partition="validation",
            scenarios=scenarios,
        )

        report = {
            "status": "development_only",
            "partition": "validation",
            "provenance": provenance,
            "eda": development_eda(train, validation),
            "evaluation": evaluation,
        }

        report_path = stage / "validation.json"

        report_path.write_text(
            json.dumps(
                report,
                indent=2,
                allow_nan=False,
            )
            + "\n",
            encoding="utf-8",
        )

        report_path.chmod(0o600)

        if output.exists() or output.is_symlink():
            raise FileExistsError("Development output already exists")

        stage.rename(output)

    print("PASS: Profile training and validation completed")
    print("Profile:", args.profile)
    print("Output:", output)
    print("Held-out data not accessed")
    print("Production deployment not approved")

    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)

    parser.add_argument(
        "--profile",
        choices=("host", "lab_api"),
        required=True,
    )

    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--approved-manifest-sha256", required=True)
    parser.add_argument("--release-id", required=True)
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)

    run(parser.parse_args())


if __name__ == "__main__":
    main()
