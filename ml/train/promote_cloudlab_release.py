import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from ml.eval.freeze_cloudlab_selection import IDENTITY_FIELDS
from ml.src.model_artifacts import file_sha256
from ml.src.model_registry import (
    load_evaluation_candidate,
    load_model_registry,
)
from ml.train.release_approval import (
    read_pinned_json,
    verify_release_evidence,
)

CONFIG_DIR = Path(__file__).resolve().parents[1] / "configs"


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")
    path.chmod(0o600)


def copy_verified(source, destination, expected_sha256):
    payload = source.read_bytes()

    if hashlib.sha256(payload).hexdigest() != expected_sha256:
        raise ValueError(f"SHA-256 mismatch: {source.name}")

    destination.write_bytes(payload)
    destination.chmod(0o600)


def promote_release(
    *,
    candidate_path,
    candidate_sha256,
    selection_path,
    selection_sha256,
    validation_path,
    test_path,
    approval_path,
    approval_sha256,
    output,
):
    """Publish an approved release without modifying trained models."""
    raw = read_pinned_json(candidate_path, candidate_sha256)

    if raw["status"] != "cloudlab_candidate":
        raise ValueError("Candidate registry required")

    provenance = raw["provenance"]

    identity = {
        field: (
            candidate_sha256
            if field == "candidate_registry_sha256"
            else provenance[field]
        )
        for field in IDENTITY_FIELDS
    }

    for name, field in (
        ("baselines.json", "baseline_config_sha256"),
        ("forecast.json", "forecast_config_sha256"),
    ):
        if file_sha256(CONFIG_DIR / name) != identity[field]:
            raise ValueError(f"Configuration mismatch: {name}")

    evidence = verify_release_evidence(
        identity=identity,
        selection_path=selection_path,
        selection_sha256=selection_sha256,
        validation_path=validation_path,
        test_path=test_path,
        approval_path=approval_path,
        approval_sha256=approval_sha256,
    )

    load_evaluation_candidate(candidate_path, candidate_sha256)

    release_provenance = {**provenance, **evidence}

    parent = output.parent.resolve(strict=True)
    output = parent / output.name

    if parent.stat().st_mode & 0o022:
        raise ValueError("Release parent must not be group/world writable")

    fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)

    try:
        fcntl.flock(fd, fcntl.LOCK_EX)

        if output.exists() or output.is_symlink():
            raise FileExistsError("Release output already exists")

        with TemporaryDirectory(prefix=".ml-release-", dir=parent) as directory:
            stage = Path(directory) / "release"
            stage.mkdir(mode=0o700)

            raw["status"] = "cloudlab_validated"
            raw["provenance"] = release_provenance

            for entry in raw["mad_models"]:
                entry["status"] = "cloudlab_validated"
                entry["provenance"] = release_provenance

            for entry in raw["isolation_forest_models"]:
                profile = entry["profile"]
                artifact_name = f"{profile}.joblib"
                manifest_name = f"{profile}.json"

                if (
                    entry["artifact"] != artifact_name
                    or entry["manifest"] != manifest_name
                ):
                    raise ValueError("Unexpected candidate artifact path")

                manifest = read_pinned_json(
                    candidate_path.parent / manifest_name,
                    entry["manifest_sha256"],
                )

                copy_verified(
                    candidate_path.parent / artifact_name,
                    stage / artifact_name,
                    manifest["sha256"],
                )

                manifest["status"] = "cloudlab_validated"
                manifest["provenance"] = release_provenance

                write_json(stage / manifest_name, manifest)

                entry["manifest_sha256"] = file_sha256(stage / manifest_name)

            for source, filename, digest in (
                (selection_path, "selection.json", evidence["selection_sha256"]),
                (
                    validation_path,
                    "validation.json",
                    evidence["validation_report_sha256"],
                ),
                (test_path, "test.json", evidence["test_report_sha256"]),
                (approval_path, "approval.json", evidence["approval_sha256"]),
            ):
                copy_verified(source, stage / filename, digest)

            write_json(stage / "registry.json", raw)

            load_model_registry(stage / "registry.json")

            if output.exists() or output.is_symlink():
                raise FileExistsError("Release output already exists")

            stage.rename(output)

    finally:
        os.close(fd)

    return output


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--candidate-sha256", required=True)
    parser.add_argument("--selection", type=Path, required=True)
    parser.add_argument("--selection-sha256", required=True)
    parser.add_argument("--validation-report", type=Path, required=True)
    parser.add_argument("--test-report", type=Path, required=True)
    parser.add_argument("--approval", type=Path, required=True)
    parser.add_argument("--approval-sha256", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)

    args = parser.parse_args()

    output = promote_release(
        candidate_path=args.candidate,
        candidate_sha256=args.candidate_sha256,
        selection_path=args.selection,
        selection_sha256=args.selection_sha256,
        validation_path=args.validation_report,
        test_path=args.test_report,
        approval_path=args.approval,
        approval_sha256=args.approval_sha256,
        output=args.output_dir,
    )

    print("Validated release published:", output)
    print("Registry:", output / "registry.json")
    print("Deployment must still be performed separately.")


if __name__ == "__main__":
    main()
