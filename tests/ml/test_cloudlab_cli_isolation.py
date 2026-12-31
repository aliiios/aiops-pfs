import json
import sys
from types import SimpleNamespace

import pytest

from ml.eval import evaluate_cloudlab_release as evaluation
from ml.src.model_artifacts import file_sha256
from ml.train import prepare_cloudlab_release as training


class DevelopmentLoaderReached(Exception):
    pass


def test_training_cli_requests_development_only(monkeypatch, tmp_path):
    def guarded_loader(root, digest, *, development_only=False):
        assert development_only is True
        raise DevelopmentLoaderReached

    monkeypatch.setattr(
        training,
        "load_approved_dataset",
        guarded_loader,
    )

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "training",
            "--dataset",
            str(tmp_path),
            "--approved-manifest-sha256",
            "a" * 64,
            "--release-id",
            "fixture-v1",
            "--source-commit",
            "b" * 40,
            "--output-dir",
            str(tmp_path / "candidate"),
        ],
    )

    with pytest.raises(DevelopmentLoaderReached):
        training.main()


@pytest.fixture
def evaluation_setup(monkeypatch, tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"runs": []}))

    digest = file_sha256(manifest)

    dataset = SimpleNamespace(
        version="fixture-v1",
        manifest_sha256=digest,
        partitions={
            "train": (),
            "validation": (),
        },
    )

    calls = []

    def guarded_loader(root, expected_sha256, *, development_only=False):
        calls.append(development_only)

        if not development_only:
            pytest.fail("Held-out dataset accessed unexpectedly")

        return dataset

    provenance = {
        "dataset_manifest_sha256": digest,
        "baseline_config_sha256": file_sha256(evaluation.CONFIG_DIR / "baselines.json"),
        "forecast_config_sha256": file_sha256(evaluation.CONFIG_DIR / "forecast.json"),
    }

    monkeypatch.setattr(
        evaluation,
        "load_approved_dataset",
        guarded_loader,
    )

    monkeypatch.setattr(
        evaluation,
        "load_evaluation_candidate",
        lambda *args: (None, provenance),
    )

    monkeypatch.setattr(
        evaluation,
        "evaluate_partition",
        lambda *args, **kwargs: {},
    )

    monkeypatch.setattr(
        evaluation,
        "development_eda",
        lambda *args: {},
    )

    output = tmp_path / "evaluation.json"

    argv = [
        "evaluation",
        "--dataset",
        str(tmp_path),
        "--approved-manifest-sha256",
        digest,
        "--registry",
        str(tmp_path / "candidate.json"),
        "--registry-sha256",
        "b" * 64,
        "--output",
        str(output),
    ]

    return argv, output, calls


def test_validation_cli_never_requests_heldout(
    monkeypatch,
    evaluation_setup,
):
    argv, output, calls = evaluation_setup

    monkeypatch.setattr(
        sys,
        "argv",
        argv + ["--partition", "validation"],
    )

    evaluation.main()

    assert calls == [True]
    assert output.exists()

    report = json.loads(output.read_text())

    assert report["partition"] == "validation"


def test_invalid_selection_prevents_heldout_access(
    monkeypatch,
    tmp_path,
    evaluation_setup,
):
    argv, output, calls = evaluation_setup

    selection = tmp_path / "selection.json"
    selection.write_text("{}")

    validation = tmp_path / "validation.json"
    validation.write_text("{}")

    monkeypatch.setattr(
        sys,
        "argv",
        argv
        + [
            "--partition",
            "test",
            "--selection",
            str(selection),
            "--selection-sha256",
            "0" * 64,
            "--validation-report",
            str(validation),
        ],
    )

    with pytest.raises(
        ValueError,
        match="Frozen selection SHA-256 mismatch",
    ):
        evaluation.main()

    assert calls == [True]
    assert not output.exists()
