import argparse
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from ml.eval.cloudlab_eda import development_eda
from ml.eval.cloudlab_evaluation import (
    anomaly_predictions,
    detection_delays,
    evaluate_cloudlab_anomalies,
    evaluate_cloudlab_forecasts,
)
from ml.eval.freeze_cloudlab_selection import verify_selection
from ml.src.config import load_baseline_config
from ml.src.forecasting import load_forecast_config
from ml.src.model_artifacts import file_sha256
from ml.src.model_registry import load_evaluation_candidate
from ml.train.prepare_cloudlab_release import load_approved_dataset

CONFIG_DIR = Path(__file__).resolve().parents[1] / "configs"


def evaluate_partition(
    examples,
    registry,
    baseline,
    forecast,
    *,
    partition="validation",
    scenarios=None,
):
    fitted = SimpleNamespace(
        if_models={key: spec.model for key, spec in registry.if_models.items()},
        mad_baselines={key: spec.baseline for key, spec in registry.mad_models.items()},
    )

    mad_thresholds = {}

    for (target, _), spec in registry.mad_models.items():
        previous = mad_thresholds.setdefault(target, spec)

        if previous.threshold != spec.threshold:
            raise ValueError("Inconsistent target MAD thresholds")

    calibrated = SimpleNamespace(
        if_thresholds=registry.if_models,
        mad_thresholds=mad_thresholds,
    )

    report = evaluate_cloudlab_anomalies(examples, fitted, calibrated, baseline)

    predictions = anomaly_predictions(examples, fitted, calibrated, baseline)

    report["detection_delays"] = {
        method: detection_delays(examples, decisions)
        for method, decisions in predictions.items()
    }

    groups = {
        "by_target": lambda item: item.window.target_id,
        "by_profile": lambda item: item.window.profile,
    }

    if scenarios is not None:
        groups["by_scenario"] = lambda item: scenarios[item.run_id]

    breakdown = {}

    for name, key in groups.items():
        subsets = {}

        for item in examples:
            subsets.setdefault(key(item), []).append(item)

        breakdown[name] = {
            group: evaluate_cloudlab_anomalies(subset, fitted, calibrated, baseline)
            for group, subset in sorted(subsets.items())
        }

    return {
        "anomalies": report,
        **breakdown,
        "disk_forecasting": evaluate_cloudlab_forecasts(
            examples,
            forecast,
            partition=partition,
        ),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--approved-manifest-sha256", required=True)
    parser.add_argument("--registry", type=Path, required=True)
    parser.add_argument("--registry-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--partition",
        choices=("validation", "test"),
        default="validation",
    )
    parser.add_argument("--selection", type=Path)
    parser.add_argument("--selection-sha256")
    parser.add_argument("--validation-report", type=Path)

    args = parser.parse_args()

    approval = (
        args.selection,
        args.selection_sha256,
        args.validation_report,
    )

    if args.partition == "test" and not all(approval):
        parser.error("Test evaluation requires a frozen selection")

    if args.partition == "validation" and any(approval):
        parser.error("Selection arguments are for test evaluation only")

    dataset = load_approved_dataset(
        args.dataset,
        args.approved_manifest_sha256,
        development_only=True,
    )

    registry, provenance = load_evaluation_candidate(
        args.registry, args.registry_sha256
    )

    if provenance["dataset_manifest_sha256"] != dataset.manifest_sha256:
        raise ValueError("Dataset provenance mismatch")

    baseline_path = CONFIG_DIR / "baselines.json"
    forecast_path = CONFIG_DIR / "forecast.json"

    if provenance["baseline_config_sha256"] != file_sha256(baseline_path):
        raise ValueError("Baseline configuration mismatch")

    if provenance["forecast_config_sha256"] != file_sha256(forecast_path):
        raise ValueError("Forecast configuration mismatch")

    manifest = (args.dataset / "manifest.json").read_bytes()

    if hashlib.sha256(manifest).hexdigest() != dataset.manifest_sha256:
        raise ValueError("Dataset manifest changed")

    scenarios = {run["run_id"]: run["scenario"] for run in json.loads(manifest)["runs"]}

    identity = {
        "dataset_version": dataset.version,
        "dataset_manifest_sha256": dataset.manifest_sha256,
        "candidate_registry_sha256": args.registry_sha256,
        "baseline_config_sha256": file_sha256(baseline_path),
        "forecast_config_sha256": file_sha256(forecast_path),
    }

    selection = None

    if args.partition == "test":
        selection = verify_selection(
            args.selection,
            args.selection_sha256,
            args.validation_report,
            identity,
        )

    if selection is not None:
        dataset = load_approved_dataset(
            args.dataset,
            args.approved_manifest_sha256,
        )

    examples = dataset.partitions[args.partition]

    report = {
        **identity,
        "partition": args.partition,
        "runs": sorted({item.run_id for item in examples}),
        "evaluation": evaluate_partition(
            examples,
            registry,
            load_baseline_config(baseline_path),
            load_forecast_config(forecast_path),
            partition=args.partition,
            scenarios=scenarios,
        ),
    }

    if selection is None:
        report["eda"] = development_eda(
            dataset.partitions["train"],
            dataset.partitions["validation"],
        )
    else:
        report["selected_methods"] = selection["selected_methods"]
        report["selection_sha256"] = args.selection_sha256
        report["validation_report_sha256"] = selection["validation_report_sha256"]

    content = json.dumps(report, indent=2, allow_nan=False)

    with args.output.open("x") as file:
        file.write(content + "\n")

    print(f"{args.partition} report saved:", args.output)
    if args.partition == "validation":
        print("Held-out test partition not evaluated.")


if __name__ == "__main__":
    main()
