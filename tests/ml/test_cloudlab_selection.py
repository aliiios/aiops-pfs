import json
import sys

import pytest

from ml.eval.evaluate_cloudlab_release import main
from ml.eval.freeze_cloudlab_selection import (
    IDENTITY_FIELDS,
    build_selection,
    verify_selection,
)
from ml.src.model_artifacts import file_sha256


@pytest.fixture
def frozen_selection(tmp_path):
    identity = dict.fromkeys(IDENTITY_FIELDS, "a" * 64)
    identity["dataset_version"] = "fixture-v1"

    metrics = {
        "coverage": 1.0,
        "tp": 2,
        "tn": 10,
        "fp": 0,
        "fn": 0,
    }

    report = {
        **identity,
        "partition": "validation",
        "evaluation": {
            "by_profile": {
                profile: {"method_specific": {"isolation_forest": metrics}}
                for profile in ("host", "lab_api")
            },
            "disk_forecasting": {"linear": {"forecast_metrics": {"evaluated": 10}}},
        },
    }

    validation = tmp_path / "validation.json"
    validation.write_text(json.dumps(report))

    selection = tmp_path / "selection.json"
    selection.write_text(
        json.dumps(
            build_selection(
                validation, "isolation_forest", "isolation_forest", "linear"
            )
        )
    )

    return selection, validation, identity


def test_verified_selection(frozen_selection):
    selection, validation, identity = frozen_selection

    result = verify_selection(selection, file_sha256(selection), validation, identity)

    assert result["status"] == "frozen_validation_selection"


def test_wrong_selection_hash(frozen_selection):
    selection, validation, identity = frozen_selection

    with pytest.raises(ValueError, match="SHA-256"):
        verify_selection(selection, "b" * 64, validation, identity)


def test_modified_validation_report(frozen_selection):
    selection, validation, identity = frozen_selection
    validation.write_text(validation.read_text() + "\n")

    with pytest.raises(ValueError, match="changed"):
        verify_selection(selection, file_sha256(selection), validation, identity)


def test_wrong_dataset_identity(frozen_selection):
    selection, validation, identity = frozen_selection
    identity["dataset_version"] = "different-dataset"

    with pytest.raises(ValueError, match="identity mismatch"):
        verify_selection(selection, file_sha256(selection), validation, identity)


def test_test_requires_frozen_selection(monkeypatch):
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "evaluation",
            "--dataset",
            "unused",
            "--approved-manifest-sha256",
            "a" * 64,
            "--registry",
            "unused.json",
            "--registry-sha256",
            "b" * 64,
            "--output",
            "unused-report.json",
            "--partition",
            "test",
        ],
    )

    with pytest.raises(SystemExit) as exc:
        main()

    assert exc.value.code == 2


def test_selection_rejects_test_report(frozen_selection):
    _, validation, _ = frozen_selection
    report = json.loads(validation.read_text())
    report["partition"] = "test"
    validation.write_text(json.dumps(report))

    with pytest.raises(ValueError, match="validation report"):
        build_selection(validation, "isolation_forest", "isolation_forest", "linear")


@pytest.fixture
def release_evidence(frozen_selection, tmp_path):
    selection, validation, identity = frozen_selection

    frozen = json.loads(selection.read_text())

    report = json.loads(validation.read_text())
    report.update(
        {
            "partition": "test",
            "selected_methods": frozen["selected_methods"],
            "selection_sha256": file_sha256(selection),
            "validation_report_sha256": file_sha256(validation),
        }
    )

    test_path = tmp_path / "test.json"
    test_path.write_text(json.dumps(report))

    approval = {
        "schema_version": 1,
        "status": "approved_for_release",
        "approved_by": "unit-test-reviewer",
        "evidence_ref": "unit-test-evidence",
        **identity,
        "selection_sha256": file_sha256(selection),
        "validation_report_sha256": file_sha256(validation),
        "test_report_sha256": file_sha256(test_path),
    }

    approval_path = tmp_path / "approval.json"
    approval_path.write_text(json.dumps(approval))

    return {
        "identity": identity,
        "selection_path": selection,
        "selection_sha256": file_sha256(selection),
        "validation_path": validation,
        "test_path": test_path,
        "approval_path": approval_path,
        "approval_sha256": file_sha256(approval_path),
    }


def test_release_evidence_accepted(release_evidence):
    from ml.train.release_approval import verify_release_evidence

    result = verify_release_evidence(**release_evidence)

    assert result["approved_by"] == "unit-test-reviewer"
    assert result["selected_methods"]["host"] == "isolation_forest"


def test_modified_release_approval_rejected(release_evidence):
    from ml.train.release_approval import verify_release_evidence

    path = release_evidence["approval_path"]
    path.write_text(path.read_text() + "\n")

    with pytest.raises(ValueError, match="SHA-256"):
        verify_release_evidence(**release_evidence)


def test_modified_test_report_rejected(release_evidence):
    from ml.train.release_approval import verify_release_evidence

    path = release_evidence["test_path"]
    path.write_text(path.read_text() + "\n")

    with pytest.raises(ValueError, match="Approval evidence mismatch"):
        verify_release_evidence(**release_evidence)


def test_unapproved_release_rejected(release_evidence):
    from ml.train.release_approval import verify_release_evidence

    path = release_evidence["approval_path"]
    approval = json.loads(path.read_text())
    approval["status"] = "pending"

    path.write_text(json.dumps(approval))
    release_evidence["approval_sha256"] = file_sha256(path)

    with pytest.raises(ValueError, match="Explicit release approval"):
        verify_release_evidence(**release_evidence)


def test_legacy_cli_rejects_even_valid_frozen_selection(
    monkeypatch,
    frozen_selection,
    tmp_path,
    capsys,
):
    from ml.eval import evaluate_cloudlab_release as evaluator

    selection, validation, identity = frozen_selection
    selection_sha = file_sha256(selection)

    verified = verify_selection(
        selection,
        selection_sha,
        validation,
        identity,
    )

    assert verified["status"] == "frozen_validation_selection"

    def forbidden(*args, **kwargs):
        pytest.fail("Dataset access must not occur")

    monkeypatch.setattr(
        evaluator,
        "load_approved_dataset",
        forbidden,
    )

    output = tmp_path / "evaluation.json"

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "evaluation",
            "--dataset",
            str(tmp_path),
            "--approved-manifest-sha256",
            "a" * 64,
            "--registry",
            str(tmp_path / "candidate.json"),
            "--registry-sha256",
            "b" * 64,
            "--partition",
            "test",
            "--selection",
            str(selection),
            "--selection-sha256",
            selection_sha,
            "--validation-report",
            str(validation),
            "--output",
            str(output),
        ],
    )

    with pytest.raises(SystemExit) as exc:
        evaluator.main()

    assert exc.value.code == 2
    assert "Legacy test evaluation is disabled" in capsys.readouterr().err
    assert not output.exists()
