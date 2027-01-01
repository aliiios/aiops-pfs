"""Evaluate an independently authorized, frozen profile."""

import argparse
import hashlib
import json
import os
from pathlib import Path
from uuid import UUID

from ml.eval.evaluate_cloudlab_release import evaluate_partition
from ml.eval.profile_holdout import verify_holdout_metadata
from ml.src.config import load_baseline_config
from ml.src.forecasting import load_forecast_config
from ml.src.model_artifacts import file_sha256
from ml.src.model_registry import load_evaluation_candidate
from ml.train.prepare_cloudlab_release import load_approved_dataset
from ml.train.release_approval import read_pinned_json

CONFIG_DIR = Path(__file__).resolve().parents[1] / "configs"

# Independently reviewed M2 reserved inventory commitment.
# Source: docs/m2/evidence/development-v1/read.sql (PR #121).
# Canonical form: sorted UUID strings, comma-separated, UTF-8.
LAB_API_RESERVED_RUN_IDS_SHA256 = (
    "6f367339c3614e12514eec4f65ff8f837cb8dcb450b7672c03e8f3a5016db3cf"
)


def reserved_inventory_sha256(run_ids):
    """Compute the canonical M2 inventory fingerprint."""
    payload = ",".join(sorted(run_ids)).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def verify_lab_api_reserved_inventory(run_ids):
    """Reject every inventory except the reviewed reserved set."""
    if len(run_ids) != 4:
        raise ValueError("Expected the four reserved lab_api runs")

    try:
        canonical = all(str(UUID(value)) == value for value in run_ids)
    except (ValueError, AttributeError, TypeError):
        canonical = False

    if not canonical:
        raise ValueError("Invalid reserved lab_api UUID inventory")

    if reserved_inventory_sha256(run_ids) != LAB_API_RESERVED_RUN_IDS_SHA256:
        raise ValueError("Reserved lab_api inventory fingerprint mismatch")


def verify_authorization(args):
    approval = read_pinned_json(
        args.authorization,
        args.authorization_sha256,
    )

    if (
        approval.get("schema_version") != 1
        or approval.get("status") != "approved_for_independent_evaluation"
        or approval.get("profile") != args.profile
    ):
        raise ValueError("Independent evaluation authorization required")

    for field in ("approved_by", "evidence_ref"):
        if not isinstance(approval.get(field), str) or not approval[field].strip():
            raise ValueError(f"Missing authorization field: {field}")

    run_ids = approval.get("test_run_ids")

    if (
        not isinstance(run_ids, list)
        or not run_ids
        or not all(isinstance(value, str) and value for value in run_ids)
        or len(set(run_ids)) != len(run_ids)
    ):
        raise ValueError("Invalid authorized test run inventory")

    if args.profile == "lab_api":
        verify_lab_api_reserved_inventory(run_ids)

    return approval


def verify_candidate_and_selection(args, approval):
    selection = read_pinned_json(
        args.selection,
        approval["selection_sha256"],
    )

    validation = read_pinned_json(
        args.validation_report,
        approval["validation_report_sha256"],
    )

    raw = read_pinned_json(
        args.candidate,
        approval["candidate_registry_sha256"],
    )

    provenance = raw["provenance"]

    expected_selection = {
        "status": "frozen_development_selection",
        "profile": args.profile,
        "production_approved": False,
        "source_commit": provenance["source_commit"],
        "dataset_manifest_sha256": approval["development_manifest_sha256"],
        "candidate_registry_sha256": approval["candidate_registry_sha256"],
        "validation_report_sha256": approval["validation_report_sha256"],
    }

    for field, expected in expected_selection.items():
        if selection.get(field) != expected:
            raise ValueError(f"Frozen selection mismatch: {field}")

    if (
        provenance.get("development_only") is not True
        or provenance.get("profile") != args.profile
        or provenance["dataset_manifest_sha256"]
        != approval["development_manifest_sha256"]
    ):
        raise ValueError("Candidate provenance mismatch")

    if (
        validation.get("partition") != "validation"
        or validation.get("status") != "development_only"
        or validation["provenance"] != provenance
    ):
        raise ValueError("Validation report identity mismatch")

    methods = {"static", "mad", "isolation_forest"}
    method = selection["selected_method"]

    if method not in methods:
        raise ValueError("Unsupported frozen method")

    validation_results = validation["evaluation"]

    anomaly_results = validation_results.get(
        "anomalies",
        validation_results,
    )

    metrics = anomaly_results["method_specific"][method]

    if selection["metrics"] != metrics:
        raise ValueError("Frozen validation metrics changed")

    if (
        metrics["coverage"] <= 0
        or metrics["tp"] + metrics["fn"] <= 0
        or metrics["tn"] + metrics["fp"] <= 0
    ):
        raise ValueError("Invalid validation class coverage")

    if args.profile == "host":
        forecast_method = selection["selected_forecast_method"]

        if forecast_method not in {"linear", "persistence"}:
            raise ValueError("Invalid frozen forecast method")

        forecast_metrics = validation_results["disk_forecasting"][forecast_method][
            "forecast_metrics"
        ]

        if forecast_metrics["evaluated"] <= 0:
            raise ValueError("Missing forecast validation evidence")

    baseline_path = CONFIG_DIR / "baselines.json"
    forecast_path = CONFIG_DIR / "forecast.json"

    for path, field in (
        (baseline_path, "baseline_config_sha256"),
        (forecast_path, "forecast_config_sha256"),
    ):
        if file_sha256(path) != provenance[field]:
            raise ValueError(f"Configuration mismatch: {path.name}")

    registry, loaded_provenance = load_evaluation_candidate(
        args.candidate,
        approval["candidate_registry_sha256"],
        profile=args.profile,
    )

    if loaded_provenance != provenance:
        raise ValueError("Loaded candidate provenance mismatch")

    if set(registry.if_models) != {args.profile}:
        raise ValueError("Unexpected candidate profiles")

    entry = raw["isolation_forest_models"][0]

    if (
        entry["profile"] != args.profile
        or entry["manifest"] != f"{args.profile}.json"
        or entry["artifact"] != f"{args.profile}.joblib"
    ):
        raise ValueError("Unexpected candidate artifact layout")

    manifest = read_pinned_json(
        args.candidate.parent / entry["manifest"],
        entry["manifest_sha256"],
    )

    if (
        entry["manifest_sha256"] != selection["model_manifest_sha256"]
        or manifest["sha256"] != selection["model_sha256"]
        or registry.if_models[args.profile].threshold != selection["threshold"]
    ):
        raise ValueError("Frozen model identity changed")

    return (
        registry,
        provenance,
        selection,
        load_baseline_config(baseline_path),
        load_forecast_config(forecast_path),
    )


def run(args):
    if args.output.exists() or args.output.is_symlink():
        raise FileExistsError("Evaluation report already exists")

    approval = verify_authorization(args)

    registry, provenance, selection, baseline, forecast = (
        verify_candidate_and_selection(args, approval)
    )

    development = read_pinned_json(
        args.development / "manifest.json",
        approval["development_manifest_sha256"],
    )

    evaluation = read_pinned_json(
        args.evaluation_dataset / "manifest.json",
        approval["evaluation_manifest_sha256"],
    )

    if development["dataset_version"] != provenance["dataset_version"]:
        raise ValueError("Development dataset version mismatch")

    approved_runs = verify_holdout_metadata(
        development,
        evaluation,
        profile=args.profile,
        approved_run_ids=approval["test_run_ids"],
    )

    original = load_approved_dataset(
        args.development,
        approval["development_manifest_sha256"],
        development_only=True,
    )

    expanded = load_approved_dataset(
        args.evaluation_dataset,
        approval["evaluation_manifest_sha256"],
        development_only=True,
    )

    for partition in ("train", "validation"):
        for dataset in (original, expanded):
            if any(
                item.window.profile != args.profile
                for item in dataset.partitions[partition]
            ):
                raise ValueError("Unexpected development profile")

    # Held-out observations are loaded only after all guards pass.
    full = load_approved_dataset(
        args.evaluation_dataset,
        approval["evaluation_manifest_sha256"],
    )

    examples = full.partitions["test"]

    if (
        {item.run_id for item in examples} != set(approved_runs)
        or {item.label for item in examples} != {"normal", "anomaly"}
        or any(
            item.window.profile != args.profile or item.window.quality != "valid"
            for item in examples
        )
    ):
        raise ValueError("Invalid held-out observations")

    scenarios = {item["run_id"]: item["scenario"] for item in evaluation["runs"]}

    result = evaluate_partition(
        examples,
        registry,
        baseline,
        forecast,
        partition="test",
        scenarios=scenarios,
    )

    report = {
        "schema_version": 1,
        "status": "independent_test_evaluated",
        "production_approved": False,
        "profile": args.profile,
        "partition": "test",
        "provenance": provenance,
        "development_manifest_sha256": approval["development_manifest_sha256"],
        "evaluation_manifest_sha256": approval["evaluation_manifest_sha256"],
        "candidate_registry_sha256": approval["candidate_registry_sha256"],
        "selection_sha256": approval["selection_sha256"],
        "validation_report_sha256": approval["validation_report_sha256"],
        "authorization_sha256": args.authorization_sha256,
        "authorization_evidence_ref": approval["evidence_ref"],
        "selected_method": selection["selected_method"],
        "selected_forecast_method": selection.get("selected_forecast_method"),
        "runs": list(approved_runs),
        "evaluation": result,
    }

    payload = json.dumps(report, indent=2, allow_nan=False) + "\n"

    fd = os.open(
        args.output,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600,
    )

    with os.fdopen(fd, "w") as output:
        output.write(payload)

    print("PASS: Independent evaluation completed")
    print("Report:", args.output)
    print("SHA-256:", file_sha256(args.output))
    print("Production release approval still required")


def main():
    parser = argparse.ArgumentParser(description=__doc__)

    parser.add_argument(
        "--profile",
        choices=("host", "lab_api"),
        required=True,
    )

    for name in (
        "development",
        "evaluation-dataset",
        "candidate",
        "selection",
        "validation-report",
        "authorization",
        "output",
    ):
        parser.add_argument(
            f"--{name}",
            type=Path,
            required=True,
        )

    parser.add_argument(
        "--authorization-sha256",
        required=True,
    )

    run(parser.parse_args())


if __name__ == "__main__":
    main()
