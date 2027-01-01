"""Freeze one development profile using validation evidence only."""

import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ml.eval.evaluate_profile_holdout import (
    verify_candidate_and_selection,
)
from ml.src.model_artifacts import file_sha256
from ml.train.release_approval import read_pinned_json

METHODS = ("static", "mad", "isolation_forest")
FORECAST_METHODS = ("linear", "persistence")


def run(args):
    if args.output.exists() or args.output.is_symlink():
        raise FileExistsError("Frozen selection already exists")

    if args.profile not in {"host", "lab_api"}:
        raise ValueError("Unsupported profile")

    if args.method not in METHODS:
        raise ValueError("Unsupported anomaly method")

    if not args.reason.strip():
        raise ValueError("Validation selection rationale required")

    if args.profile == "host":
        if args.forecast_method not in FORECAST_METHODS:
            raise ValueError("Host forecast selection required")
    elif args.forecast_method is not None:
        raise ValueError("Forecast selection is host-only")

    raw = read_pinned_json(
        args.candidate,
        args.candidate_sha256,
    )

    validation = read_pinned_json(
        args.validation_report,
        args.validation_report_sha256,
    )

    provenance = raw["provenance"]

    if (
        raw["status"] != "cloudlab_candidate"
        or provenance.get("development_only") is not True
        or provenance.get("profile") != args.profile
        or provenance["dataset_manifest_sha256"] != args.development_manifest_sha256
    ):
        raise ValueError("Candidate identity mismatch")

    if (
        validation.get("partition") != "validation"
        or validation.get("status") != "development_only"
        or validation["provenance"] != provenance
    ):
        raise ValueError("Invalid validation report")

    entries = raw["isolation_forest_models"]

    if len(entries) != 1:
        raise ValueError("Exactly one model profile required")

    entry = entries[0]

    if (
        entry["profile"] != args.profile
        or entry["manifest"] != f"{args.profile}.json"
        or entry["artifact"] != f"{args.profile}.joblib"
    ):
        raise ValueError("Unexpected model artifact layout")

    manifest = read_pinned_json(
        args.candidate.parent / entry["manifest"],
        entry["manifest_sha256"],
    )

    evaluation = validation["evaluation"]

    anomalies = evaluation.get(
        "anomalies",
        evaluation,
    )

    metrics = anomalies["method_specific"][args.method]

    selection = {
        "schema_version": 1,
        "status": "frozen_development_selection",
        "profile": args.profile,
        "selected_method": args.method,
        "selection_criterion": args.reason,
        "dataset_manifest_sha256": (args.development_manifest_sha256),
        "source_commit": provenance["source_commit"],
        "candidate_registry_sha256": args.candidate_sha256,
        "validation_report_sha256": (args.validation_report_sha256),
        "model_sha256": manifest["sha256"],
        "model_manifest_sha256": entry["manifest_sha256"],
        "threshold": manifest["threshold"],
        "metrics": metrics,
        "production_approved": False,
    }

    if args.profile == "host":
        selection["selected_forecast_method"] = args.forecast_method

    with TemporaryDirectory(
        prefix=".profile-selection-",
        dir=args.output.parent,
    ) as directory:
        stage = Path(directory) / "selection.json"

        stage.write_text(
            json.dumps(
                selection,
                indent=2,
                allow_nan=False,
            )
            + "\n",
            encoding="utf-8",
        )

        stage.chmod(0o600)

        verification_args = SimpleNamespace(
            profile=args.profile,
            candidate=args.candidate,
            validation_report=args.validation_report,
            selection=stage,
        )

        expected_pins = {
            "selection_sha256": file_sha256(stage),
            "validation_report_sha256": (args.validation_report_sha256),
            "candidate_registry_sha256": (args.candidate_sha256),
            "development_manifest_sha256": (args.development_manifest_sha256),
        }

        verify_candidate_and_selection(
            verification_args,
            expected_pins,
        )

        os.link(stage, args.output)

    print("PASS: Development selection frozen")
    print("Profile:", args.profile)
    print("Selected method:", args.method)
    print("Threshold:", selection["threshold"])
    print("SHA-256:", file_sha256(args.output))
    print("Held-out evaluation remains pending")

    return args.output


def main():
    parser = argparse.ArgumentParser(description=__doc__)

    parser.add_argument(
        "--profile",
        choices=("host", "lab_api"),
        required=True,
    )

    parser.add_argument(
        "--method",
        choices=METHODS,
        required=True,
    )

    parser.add_argument(
        "--forecast-method",
        choices=FORECAST_METHODS,
    )

    parser.add_argument("--reason", required=True)

    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--candidate-sha256", required=True)

    parser.add_argument(
        "--validation-report",
        type=Path,
        required=True,
    )

    parser.add_argument(
        "--validation-report-sha256",
        required=True,
    )

    parser.add_argument(
        "--development-manifest-sha256",
        required=True,
    )

    parser.add_argument("--output", type=Path, required=True)

    run(parser.parse_args())


if __name__ == "__main__":
    main()
