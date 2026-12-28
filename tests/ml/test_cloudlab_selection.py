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
