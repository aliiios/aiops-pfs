"""Compose two independently evaluated, explicitly approved profiles."""

import argparse
import fcntl
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ml.eval.evaluate_profile_holdout import (
    verify_authorization,
    verify_candidate_and_selection,
)
from ml.src.model_artifacts import file_sha256
from ml.src.model_registry import load_model_registry
from ml.train.promote_cloudlab_release import (
    copy_verified,
    write_json,
)
from ml.train.release_approval import (
    SUPPORTED_SELECTION,
    read_pinned_json,
)

PROFILES = ("host", "lab_api")

IDENTITY_FIELDS = (
    "candidate_registry_sha256",
    "development_manifest_sha256",
    "evaluation_manifest_sha256",
    "selection_sha256",
    "validation_report_sha256",
)

DIGEST_FIELDS = (
    *IDENTITY_FIELDS,
    "authorization_sha256",
    "test_report_sha256",
)


def profile_paths(work):
    return {
        "candidate": work / "candidate/candidate-registry.json",
        "selection": work / "development-selection.json",
        "validation_report": work / "validation.json",
        "authorization": work / "authorization.json",
        "test_report": work / "independent-test.json",
    }


def verify_profile(profile, work, pins):
    if set(pins) != set(DIGEST_FIELDS) | {"test_run_ids"}:
        raise ValueError("Unexpected profile approval fields")

    for field in DIGEST_FIELDS:
        if not isinstance(pins[field], str) or not re.fullmatch(
            r"[a-f0-9]{64}", pins[field]
        ):
            raise ValueError(f"Invalid fingerprint: {field}")

    paths = profile_paths(work)

    args = SimpleNamespace(
        profile=profile,
        authorization_sha256=pins["authorization_sha256"],
        **paths,
    )

    authorization = verify_authorization(args)

    for field in IDENTITY_FIELDS:
        if authorization[field] != pins[field]:
            raise ValueError(f"Authorized identity mismatch: {field}")

    if authorization["test_run_ids"] != pins["test_run_ids"]:
        raise ValueError("Approved test inventory mismatch")

    report = read_pinned_json(
        paths["test_report"],
        pins["test_report_sha256"],
    )

    registry, provenance, selection, _, _ = verify_candidate_and_selection(
        args, authorization
    )

    expected = {
        "schema_version": 1,
        "status": "independent_test_evaluated",
        "production_approved": False,
        "partition": "test",
        "profile": profile,
        "provenance": provenance,
        "authorization_sha256": pins["authorization_sha256"],
        "authorization_evidence_ref": (authorization["evidence_ref"]),
        "selected_method": selection["selected_method"],
        "selected_forecast_method": selection.get("selected_forecast_method"),
        "runs": sorted(pins["test_run_ids"]),
        **{field: pins[field] for field in IDENTITY_FIELDS},
    }

    for field, value in expected.items():
        if report.get(field) != value:
            raise ValueError(f"Independent test mismatch: {field}")

    method = selection["selected_method"]

    if method != SUPPORTED_SELECTION[profile]:
        raise ValueError("Anomaly method requires runtime policy review")

    metrics = report["evaluation"]["anomalies"]["method_specific"][method]

    if (
        not 0 < metrics["coverage"] <= 1
        or metrics["tp"] + metrics["fn"] <= 0
        or metrics["tn"] + metrics["fp"] <= 0
    ):
        raise ValueError("Insufficient independent test coverage")

    if profile == "host":
        forecast_method = selection["selected_forecast_method"]

        if forecast_method != SUPPORTED_SELECTION["forecast"]:
            raise ValueError("Forecast requires runtime policy review")

        forecast = report["evaluation"]["disk_forecasting"][forecast_method][
            "forecast_metrics"
        ]

        if forecast["evaluated"] <= 0:
            raise ValueError("Missing independent forecasting evidence")

    raw = read_pinned_json(
        paths["candidate"],
        pins["candidate_registry_sha256"],
    )

    entry = raw["isolation_forest_models"][0]

    manifest = read_pinned_json(
        paths["candidate"].parent / entry["manifest"],
        entry["manifest_sha256"],
    )

    return {
        "paths": paths,
        "raw": raw,
        "manifest": manifest,
        "provenance": provenance,
        "selection": selection,
        "pins": pins,
        "threshold": registry.if_models[profile].threshold,
    }


def compose_release(
    *,
    host_work,
    lab_api_work,
    approval_path,
    approval_sha256,
    output,
):
    approval = read_pinned_json(
        approval_path,
        approval_sha256,
    )

    if (
        approval.get("schema_version") != 1
        or approval.get("status") != "approved_for_release"
    ):
        raise ValueError("Explicit production release approval required")

    for field in ("approved_by", "evidence_ref"):
        value = approval.get(field)

        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"Missing approval field: {field}")

    if set(approval["profiles"]) != set(PROFILES):
        raise ValueError("Both approved profiles are required")

    parent = output.parent.resolve(strict=True)

    if parent.stat().st_mode & 0o022:
        raise ValueError("Unprotected release parent directory")

    output = parent / output.name

    fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)

    try:
        fcntl.flock(fd, fcntl.LOCK_EX)

        if output.exists() or output.is_symlink():
            raise FileExistsError("Production release already exists")

        verified = {}

        for profile, work in (
            ("host", host_work),
            ("lab_api", lab_api_work),
        ):
            verified[profile] = verify_profile(
                profile,
                work,
                approval["profiles"][profile],
            )

        seen_runs = set()

        for profile in PROFILES:
            item = verified[profile]

            runs = (
                set(item["provenance"]["training_runs"])
                | set(item["provenance"]["validation_runs"])
                | set(item["pins"]["test_run_ids"])
            )

            if seen_runs & runs:
                raise ValueError("Run inventory overlaps across profiles")

            seen_runs.update(runs)

        release = {
            "schema_version": 1,
            "status": "cloudlab_validated",
            "provenance": {
                "approval_sha256": approval_sha256,
                "approved_by": approval["approved_by"],
                "approval_evidence_ref": approval["evidence_ref"],
                "selected_methods": dict(SUPPORTED_SELECTION),
                "profiles": {},
            },
            "mad_models": [],
            "isolation_forest_models": [],
        }

        with TemporaryDirectory(
            prefix=".profile-release-",
            dir=parent,
        ) as directory:
            stage = Path(directory) / "release"
            stage.mkdir(mode=0o700)

            for profile in PROFILES:
                item = verified[profile]

                provenance = {
                    **item["provenance"],
                    "release_approval_sha256": approval_sha256,
                    "release_approved_by": approval["approved_by"],
                    "release_evidence_ref": approval["evidence_ref"],
                    "independent_evaluation": item["pins"],
                    "selected_method": (item["selection"]["selected_method"]),
                    "selected_forecast_method": (
                        item["selection"].get("selected_forecast_method")
                    ),
                }

                release["provenance"]["profiles"][profile] = provenance

                source = item["paths"]["candidate"].parent

                manifest = dict(item["manifest"])
                artifact_name = f"{profile}.joblib"
                manifest_name = f"{profile}.json"

                copy_verified(
                    source / artifact_name,
                    stage / artifact_name,
                    manifest["sha256"],
                )

                manifest["status"] = "cloudlab_validated"
                manifest["provenance"] = provenance

                write_json(stage / manifest_name, manifest)

                release["isolation_forest_models"].append(
                    {
                        "profile": profile,
                        "artifact": artifact_name,
                        "manifest": manifest_name,
                        "manifest_sha256": file_sha256(stage / manifest_name),
                    }
                )

                for original in item["raw"]["mad_models"]:
                    release["mad_models"].append(
                        {
                            **original,
                            "status": "cloudlab_validated",
                            "provenance": provenance,
                        }
                    )

                evidence_files = (
                    (
                        "candidate",
                        "candidate-registry.json",
                        "candidate_registry_sha256",
                    ),
                    (
                        "selection",
                        "selection.json",
                        "selection_sha256",
                    ),
                    (
                        "validation_report",
                        "validation.json",
                        "validation_report_sha256",
                    ),
                    (
                        "authorization",
                        "authorization.json",
                        "authorization_sha256",
                    ),
                    (
                        "test_report",
                        "test.json",
                        "test_report_sha256",
                    ),
                )

                for key, filename, digest in evidence_files:
                    copy_verified(
                        item["paths"][key],
                        stage / f"{profile}-{filename}",
                        item["pins"][digest],
                    )

            copy_verified(
                approval_path,
                stage / "approval.json",
                approval_sha256,
            )

            write_json(stage / "registry.json", release)

            loaded = load_model_registry(stage / "registry.json")

            if set(loaded.if_models) != set(PROFILES):
                raise ValueError("Incomplete production registry")

            for profile in PROFILES:
                if (
                    loaded.if_models[profile].threshold
                    != verified[profile]["threshold"]
                ):
                    raise ValueError("Production threshold changed")

            if output.exists() or output.is_symlink():
                raise FileExistsError("Release output already exists")

            stage.rename(output)

    finally:
        os.close(fd)

    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)

    parser.add_argument("--host-work", type=Path, required=True)
    parser.add_argument("--lab-api-work", type=Path, required=True)
    parser.add_argument("--approval", type=Path, required=True)
    parser.add_argument("--approval-sha256", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)

    args = parser.parse_args()

    output = compose_release(
        host_work=args.host_work,
        lab_api_work=args.lab_api_work,
        approval_path=args.approval,
        approval_sha256=args.approval_sha256,
        output=args.output_dir,
    )

    print("PASS: Combined production registry published")
    print("Registry:", output / "registry.json")
    print(
        "Registry SHA-256:",
        file_sha256(output / "registry.json"),
    )
    print("Service activation requires separate approval")


if __name__ == "__main__":
    main()
