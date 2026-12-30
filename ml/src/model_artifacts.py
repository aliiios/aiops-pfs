import hashlib
import io
import json
import sys
from dataclasses import dataclass
from importlib.metadata import version
from math import isfinite
from pathlib import Path

import joblib
from sklearn.ensemble import IsolationForest
from sklearn.exceptions import NotFittedError
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.utils.validation import check_is_fitted

from ml.src.isolation_forest import IsolationForestModel


@dataclass(frozen=True)
class FrozenModel:
    model: IsolationForestModel
    threshold: float
    model_version: str


def runtime_versions():
    """Return the runtime compatibility requirements."""
    packages = [
        "numpy",
        "pandas",
        "scipy",
        "scikit-learn",
        "joblib",
        "threadpoolctl",
    ]

    return {
        "python": f"{sys.version_info.major}.{sys.version_info.minor}",
        **{package: version(package) for package in packages},
    }


def file_sha256(path: Path) -> str:
    """Calculate the SHA-256 fingerprint of a file."""
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def save_frozen_model(
    bundle: FrozenModel,
    artifact_path: Path,
    manifest_path: Path,
    *,
    provenance: dict,
    status: str = "synthetic_provisional",
):
    """Save a versioned model without overwriting existing artifacts."""
    if status not in (
        "synthetic_provisional",
        "cloudlab_candidate",
        "cloudlab_validated",
    ):
        raise ValueError("Invalid model status")

    if not isfinite(bundle.threshold):
        raise ValueError("Invalid model threshold")

    if not bundle.model_version.strip():
        raise ValueError("Missing model version")

    if artifact_path.exists() or manifest_path.exists():
        raise FileExistsError("Model version already exists")

    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)

    with artifact_path.open("xb") as file:
        joblib.dump(bundle, file, compress=3)

    manifest = {
        "model_version": bundle.model_version,
        "status": status,
        "method": "isolation_forest",
        "artifact_filename": artifact_path.name,
        "sha256": file_sha256(artifact_path),
        "threshold": bundle.threshold,
        "feature_names": list(bundle.model.feature_names),
        "score_convention": "-decision_function",
        "runtime": runtime_versions(),
        "python_full_version": sys.version.split()[0],
        "provenance": provenance,
    }

    with manifest_path.open("x", encoding="utf-8") as file:
        json.dump(
            manifest,
            file,
            indent=2,
            allow_nan=False,
        )

        file.write("\n")

    return manifest


def load_verified_model(
    artifact_path: Path,
    manifest_path: Path,
    *,
    expected_manifest_sha256: str | None = None,
) -> FrozenModel:
    """Load only artifacts and manifests from trusted sources."""
    manifest_bytes = manifest_path.read_bytes()

    if (
        expected_manifest_sha256 is not None
        and hashlib.sha256(manifest_bytes).hexdigest() != expected_manifest_sha256
    ):
        raise ValueError("Manifest SHA-256 mismatch")

    manifest = json.loads(manifest_bytes)

    if manifest["artifact_filename"] != artifact_path.name:
        raise ValueError("Artifact filename mismatch")

    if manifest["runtime"] != runtime_versions():
        raise ValueError("Incompatible runtime versions")

    payload = artifact_path.read_bytes()

    actual_hash = hashlib.sha256(payload).hexdigest()

    if actual_hash != manifest["sha256"]:
        raise ValueError("Model SHA-256 mismatch")

    bundle = joblib.load(io.BytesIO(payload))

    if not isinstance(bundle, FrozenModel):
        raise TypeError("Invalid model bundle")

    if not isinstance(bundle.model, IsolationForestModel):
        raise TypeError("Invalid Isolation Forest model")

    pipeline = bundle.model.pipeline

    if not isinstance(pipeline, Pipeline):
        raise TypeError("Invalid Isolation Forest pipeline")

    if list(pipeline.named_steps) != ["scaler", "forest"]:
        raise ValueError("Unexpected Isolation Forest pipeline steps")

    scaler = pipeline.named_steps["scaler"]
    forest = pipeline.named_steps["forest"]

    if not isinstance(scaler, StandardScaler):
        raise TypeError("Invalid model scaler")

    if not isinstance(forest, IsolationForest):
        raise TypeError("Invalid Isolation Forest estimator")

    try:
        check_is_fitted(scaler)
        check_is_fitted(forest)
    except NotFittedError as exc:
        raise ValueError("Unfitted Isolation Forest artifact") from exc

    expected_features = len(bundle.model.feature_names)

    if (
        scaler.n_features_in_ != expected_features
        or forest.n_features_in_ != expected_features
    ):
        raise ValueError("Model feature count mismatch")

    if bundle.model_version != manifest["model_version"]:
        raise ValueError("Model version mismatch")

    if bundle.threshold != manifest["threshold"]:
        raise ValueError("Model threshold mismatch")

    if list(bundle.model.feature_names) != manifest["feature_names"]:
        raise ValueError("Model feature order mismatch")

    return bundle
