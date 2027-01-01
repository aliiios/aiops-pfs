import json
from types import SimpleNamespace
from uuid import UUID

import pytest

from ml.eval import evaluate_profile_holdout as evaluator
from ml.src.model_artifacts import file_sha256


@pytest.fixture
def evaluation_args(tmp_path, monkeypatch):
    reserved = [str(UUID(int=i)) for i in range(1, 5)]

    monkeypatch.setattr(
        evaluator,
        "LAB_API_RESERVED_RUN_IDS_SHA256",
        evaluator.reserved_inventory_sha256(reserved),
    )

    approval = {
        "schema_version": 1,
        "status": "approved_for_independent_evaluation",
        "profile": "lab_api",
        "approved_by": "synthetic-test-fixture",
        "evidence_ref": "synthetic-evidence",
        "test_run_ids": reserved,
        "selection_sha256": "a" * 64,
        "validation_report_sha256": "b" * 64,
        "candidate_registry_sha256": "c" * 64,
        "development_manifest_sha256": "d" * 64,
        "evaluation_manifest_sha256": "e" * 64,
    }

    authorization = tmp_path / "authorization.json"
    authorization.write_text(json.dumps(approval))

    selection = tmp_path / "selection.json"
    selection.write_text("{}")

    args = SimpleNamespace(
        profile="lab_api",
        authorization=authorization,
        authorization_sha256=file_sha256(authorization),
        selection=selection,
        validation_report=tmp_path / "validation.json",
        candidate=tmp_path / "candidate.json",
        development=tmp_path / "development",
        evaluation_dataset=tmp_path / "evaluation",
        output=tmp_path / "test-report.json",
    )

    return args, approval


def forbid_dataset_loading(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Dataset loading must not occur")

    monkeypatch.setattr(
        evaluator,
        "load_approved_dataset",
        forbidden,
    )


def test_missing_approval_prevents_loading(
    monkeypatch,
    evaluation_args,
):
    args, _ = evaluation_args
    args.authorization.unlink()

    forbid_dataset_loading(monkeypatch)

    with pytest.raises(FileNotFoundError):
        evaluator.run(args)

    assert not args.output.exists()


def test_invalid_approval_hash_prevents_loading(
    monkeypatch,
    evaluation_args,
):
    args, _ = evaluation_args
    args.authorization_sha256 = "0" * 64

    forbid_dataset_loading(monkeypatch)

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        evaluator.run(args)

    assert not args.output.exists()


def test_unapproved_status_prevents_loading(
    monkeypatch,
    evaluation_args,
):
    args, approval = evaluation_args
    approval["status"] = "pending"

    args.authorization.write_text(json.dumps(approval))
    args.authorization_sha256 = file_sha256(args.authorization)

    forbid_dataset_loading(monkeypatch)

    with pytest.raises(ValueError, match="authorization required"):
        evaluator.run(args)

    assert not args.output.exists()


def test_wrong_reserved_inventory_prevents_loading(
    monkeypatch,
    evaluation_args,
):
    args, approval = evaluation_args
    approval["test_run_ids"] = ["run-a"]

    args.authorization.write_text(json.dumps(approval))
    args.authorization_sha256 = file_sha256(args.authorization)

    forbid_dataset_loading(monkeypatch)

    with pytest.raises(ValueError, match="four reserved"):
        evaluator.run(args)

    assert not args.output.exists()


def test_modified_selection_prevents_loading(
    monkeypatch,
    evaluation_args,
):
    args, _ = evaluation_args

    forbid_dataset_loading(monkeypatch)

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        evaluator.run(args)

    assert not args.output.exists()


def test_existing_report_not_overwritten(
    monkeypatch,
    evaluation_args,
):
    args, _ = evaluation_args
    args.output.write_text("original report")

    forbid_dataset_loading(monkeypatch)

    with pytest.raises(FileExistsError):
        evaluator.run(args)

    assert args.output.read_text() == "original report"


def test_production_inventory_pin_matches_reviewed_m2_digest():
    assert evaluator.LAB_API_RESERVED_RUN_IDS_SHA256 == (
        "6f367339c3614e12514eec4f65ff8f837cb8dcb450b7672c03e8f3a5016db3cf"
    )


@pytest.mark.parametrize("case", ["missing", "malformed", "substitute"])
def test_reserved_inventory_rejected_before_loading(
    monkeypatch,
    evaluation_args,
    case,
):
    args, approval = evaluation_args

    if case == "missing":
        del approval["test_run_ids"]
        message = "Invalid authorized test run inventory"

    elif case == "malformed":
        approval["test_run_ids"] = [f"invalid-{i}" for i in range(4)]
        message = "Invalid reserved lab_api UUID inventory"

    else:
        approval["test_run_ids"] = [str(UUID(int=i)) for i in range(101, 105)]
        message = "Reserved lab_api inventory fingerprint mismatch"

    args.authorization.write_text(json.dumps(approval))
    args.authorization_sha256 = file_sha256(args.authorization)

    forbid_dataset_loading(monkeypatch)

    with pytest.raises(ValueError, match=message):
        evaluator.run(args)

    assert not args.output.exists()
