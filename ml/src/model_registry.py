import hashlib
import json
import re
from dataclasses import dataclass
from math import isfinite
from pathlib import Path

from ml.src.feature_extraction import FEATURE_NAMES
from ml.src.if_inference import IFModelSpec
from ml.src.input_validation import TARGET_PROFILES
from ml.src.mad_inference import MADModelSpec
from ml.src.model_artifacts import load_verified_model
from ml.src.robust_baseline import MADBaseline


@dataclass(frozen=True)
class ModelRegistry:
    mad_models: dict[tuple[str, str], MADModelSpec]
    if_models: dict[str, IFModelSpec]


def _provenance(entry, status="cloudlab_validated"):
    if entry["status"] != status:
        raise ValueError("Only validated CloudLab models are accepted")

    metadata = entry["provenance"]
    version = metadata["dataset_version"]
    digest = metadata["dataset_manifest_sha256"]

    if not isinstance(version, str) or not version.strip():
        raise ValueError("Missing dataset version")

    if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
        raise ValueError("Invalid dataset manifest SHA-256")


def _number(value):
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError("Expected a finite numeric parameter")

    return float(value)


def _require_protected(path):
    if path.stat().st_mode & 0o022:
        raise ValueError("Model registry path is group- or world-writable")


def _model_path(root, value):
    path = Path(value)

    if path.is_absolute() or ".." in path.parts:
        raise ValueError("Model path must remain inside the registry directory")

    resolved = (root / path).resolve()

    if not resolved.is_relative_to(root) or not resolved.is_file():
        raise ValueError("Invalid registry file path")

    _require_protected(resolved)

    for parent in resolved.parents:
        _require_protected(parent)
        if parent == root:
            break

    return resolved


def load_model_registry(path: Path) -> ModelRegistry:
    return _load_registry(path)[0]


def load_evaluation_candidate(
    path: Path,
    expected_sha256: str,
    *,
    profile: str | None = None,
):
    """Load frozen candidates for offline evaluation only."""
    if not re.fullmatch("[a-f0-9]{64}", expected_sha256):
        raise ValueError("Invalid candidate registry SHA-256")

    return _load_registry(
        path,
        status="cloudlab_candidate",
        expected_sha256=expected_sha256,
        evaluation_profile=profile,
    )


def _load_registry(
    path: Path,
    *,
    status="cloudlab_validated",
    expected_sha256=None,
    evaluation_profile=None,
):
    """Load a registry from a trusted, read-only model directory."""
    if evaluation_profile is not None and (
        status != "cloudlab_candidate" or evaluation_profile not in FEATURE_NAMES
    ):
        raise ValueError("Invalid offline evaluation profile")

    path = path.resolve()
    root = path.parent

    _require_protected(root)
    _require_protected(path)

    payload = path.read_bytes()

    if (
        expected_sha256 is not None
        and hashlib.sha256(payload).hexdigest() != expected_sha256
    ):
        raise ValueError("Candidate registry SHA-256 mismatch")

    raw = json.loads(payload)

    if status == "cloudlab_candidate":
        _provenance(raw, status)

    if type(raw["schema_version"]) is not int or raw["schema_version"] != 1:
        raise ValueError("Unsupported model registry schema")

    mad_models = {}
    if_models = {}

    for entry in raw["mad_models"]:
        _provenance(entry, status)

        if status == "cloudlab_candidate" and entry["provenance"] != raw["provenance"]:
            raise ValueError("Candidate provenance mismatch")

        target = entry["target_id"]
        metric = entry["metric"]

        if target not in TARGET_PROFILES:
            raise ValueError("Unknown MAD target")

        applicable = {"cpu_pct"}

        if TARGET_PROFILES[target] == "host":
            applicable.add("disk_pct")

        key = (target, metric)

        if metric not in applicable or key in mad_models:
            raise ValueError("Invalid or duplicate MAD registration")

        center = _number(entry["center"])
        mad = _number(entry["mad"])
        samples = entry["n_samples"]

        if not 0 <= center <= 100 or not 0 < mad <= 100:
            raise ValueError("Invalid MAD statistics")

        if type(samples) is not int or samples < 5:
            raise ValueError("Insufficient MAD training samples")

        mad_models[key] = MADModelSpec(
            model_version=entry["model_version"],
            threshold=_number(entry["threshold"]),
            baseline=MADBaseline(center, mad, samples),
        )

    for entry in raw["isolation_forest_models"]:
        profile = entry["profile"]

        if profile not in FEATURE_NAMES or profile in if_models:
            raise ValueError("Invalid or duplicate Isolation Forest profile")

        artifact = _model_path(root, entry["artifact"])
        manifest_path = _model_path(root, entry["manifest"])

        expected_hash = entry["manifest_sha256"]

        if not isinstance(expected_hash, str) or not re.fullmatch(
            "[a-f0-9]{64}", expected_hash
        ):
            raise ValueError("Invalid manifest SHA-256")

        manifest_bytes = manifest_path.read_bytes()

        if hashlib.sha256(manifest_bytes).hexdigest() != expected_hash:
            raise ValueError("Manifest SHA-256 mismatch")

        manifest = json.loads(manifest_bytes)

        _provenance(manifest, status)

        if (
            status == "cloudlab_candidate"
            and manifest["provenance"] != raw["provenance"]
        ):
            raise ValueError("Candidate provenance mismatch")

        if manifest["method"] != "isolation_forest":
            raise ValueError("Incorrect model method")

        if manifest["score_convention"] != "-decision_function":
            raise ValueError("Incorrect Isolation Forest score convention")

        if manifest["feature_names"] != list(FEATURE_NAMES[profile]):
            raise ValueError("Incorrect profile feature order")

        _number(manifest["threshold"])

        bundle = load_verified_model(
            artifact,
            manifest_path,
            expected_manifest_sha256=expected_hash,
        )

        if_models[profile] = IFModelSpec(
            model_version=bundle.model_version,
            threshold=bundle.threshold,
            model=bundle.model,
        )

    required_profiles = (
        set(FEATURE_NAMES) if evaluation_profile is None else {evaluation_profile}
    )

    if set(if_models) != required_profiles:
        if evaluation_profile is None:
            raise ValueError("Both Isolation Forest profiles are required")

        raise ValueError("Candidate does not match offline evaluation profile")

    if evaluation_profile is not None and any(
        TARGET_PROFILES[target] != evaluation_profile for target, _ in mad_models
    ):
        raise ValueError("Unexpected MAD evaluation profile")

    if not mad_models and status == "cloudlab_validated":
        raise ValueError("At least one usable MAD model is required")

    return ModelRegistry(mad_models, if_models), raw.get("provenance")
