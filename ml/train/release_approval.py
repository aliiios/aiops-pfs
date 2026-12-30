import hashlib
import json

from ml.eval.freeze_cloudlab_selection import (
    IDENTITY_FIELDS,
    verify_selection,
)
from ml.src.model_artifacts import file_sha256

SUPPORTED_SELECTION = {
    "host": "isolation_forest",
    "lab_api": "isolation_forest",
    "forecast": "linear",
}


def read_pinned_json(path, expected_sha256):
    payload = path.read_bytes()

    if hashlib.sha256(payload).hexdigest() != expected_sha256:
        raise ValueError(f"SHA-256 mismatch: {path.name}")

    return json.loads(payload)


def verify_release_evidence(
    *,
    identity,
    selection_path,
    selection_sha256,
    validation_path,
    test_path,
    approval_path,
    approval_sha256,
):
    selection = verify_selection(
        selection_path,
        selection_sha256,
        validation_path,
        identity,
    )

    methods = selection["selected_methods"]

    if methods != SUPPORTED_SELECTION:
        raise ValueError("Selected methods require an M4 runtime policy update")

    approval = read_pinned_json(approval_path, approval_sha256)

    if approval["schema_version"] != 1 or approval["status"] != "approved_for_release":
        raise ValueError("Explicit release approval required")

    for field in ("approved_by", "evidence_ref"):
        if not isinstance(approval[field], str) or not approval[field].strip():
            raise ValueError(f"Missing approval field: {field}")

    expected = {
        **{field: identity[field] for field in IDENTITY_FIELDS},
        "selection_sha256": selection_sha256,
        "validation_report_sha256": selection["validation_report_sha256"],
        "test_report_sha256": file_sha256(test_path),
    }

    for field, value in expected.items():
        if approval[field] != value:
            raise ValueError(f"Approval evidence mismatch: {field}")

    report = read_pinned_json(
        test_path,
        approval["test_report_sha256"],
    )

    if report["partition"] != "test":
        raise ValueError("Held-out test report required")

    for field in IDENTITY_FIELDS:
        if report[field] != identity[field]:
            raise ValueError(f"Test identity mismatch: {field}")

    if (
        report["selection_sha256"] != selection_sha256
        or report["selected_methods"] != methods
        or report["validation_report_sha256"] != selection["validation_report_sha256"]
    ):
        raise ValueError("Test selection mismatch")

    evaluation = report["evaluation"]

    for profile in ("host", "lab_api"):
        metrics = evaluation["by_profile"][profile]["method_specific"][methods[profile]]

        if not 0 < metrics["coverage"] <= 1:
            raise ValueError(f"Missing test coverage: {profile}")

        if metrics["tp"] + metrics["fn"] <= 0:
            raise ValueError(f"Missing test anomalies: {profile}")

        if metrics["tn"] + metrics["fp"] <= 0:
            raise ValueError(f"Missing test normals: {profile}")

    forecast = evaluation["disk_forecasting"][methods["forecast"]]

    if forecast["forecast_metrics"]["evaluated"] <= 0:
        raise ValueError("Missing disk forecasting evaluation")

    return {
        **expected,
        "approval_sha256": approval_sha256,
        "approved_by": approval["approved_by"],
        "approval_evidence_ref": approval["evidence_ref"],
        "selected_methods": methods,
    }
