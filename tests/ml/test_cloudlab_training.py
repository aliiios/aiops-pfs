from dataclasses import replace
from datetime import UTC, datetime, timedelta
from math import isfinite

import pytest

from ml.src.dataset_loader import DatasetExample
from ml.src.feature_extraction import FEATURE_NAMES
from ml.src.input_validation import (
    ALL_METRICS,
    PROFILE_METRICS,
    TARGET_PROFILES,
    validate_feature_window,
)
from ml.train.cloudlab_calibration import calibrate_cloudlab_models
from ml.train.cloudlab_training import fit_cloudlab_training

TARGETS = ("s1.host", "s3.lab-api")


def make_example(target, index, *, anomaly=False):
    profile = TARGET_PROFILES[target]

    timestamp = datetime(2026, 12, 20, 12, 0, tzinfo=UTC) + timedelta(minutes=index)

    values = dict.fromkeys(ALL_METRICS)

    for metric in PROFILE_METRICS[profile]:
        values[metric] = float(20 + index)

    values["cpu_pct"] = 95.0 if anomaly else float(20 + index)

    if profile == "host":
        values["disk_pct"] = 35.0
        values["uptime_s"] = 1000.0 + index * 60
    else:
        values["latency_ms"] = 1000.0 if anomaly else 30.0
        values["err_pct"] = 10.0 if anomaly else 0.0
        values["availability"] = 1

    window = validate_feature_window(
        {
            **values,
            "target_id": target,
            "window_end": timestamp,
            "ingested_at": timestamp + timedelta(seconds=20),
            "quality": "valid",
            "schema_version": 1,
            "counts": {name: 4 for name in PROFILE_METRICS[profile]},
        }
    )

    return DatasetExample(
        window=window,
        run_id=f"fixture-{target}",
        label="anomaly" if anomaly else "normal",
        phase="fault" if anomaly else None,
        evidence_ref="unit-test-fixture",
    )


@pytest.fixture
def training():
    return tuple(
        make_example(target, index) for target in TARGETS for index in range(8)
    )


@pytest.fixture
def validation():
    return tuple(
        example
        for target in TARGETS
        for example in (
            make_example(target, 10),
            make_example(target, 11, anomaly=True),
        )
    )


def test_fit_both_profiles(training):
    models = fit_cloudlab_training(training)

    assert set(models.if_models) == {"host", "lab_api"}

    for profile, model in models.if_models.items():
        assert model.feature_names == FEATURE_NAMES[profile]


def test_target_specific_mad(training):
    models = fit_cloudlab_training(training)

    for target in TARGETS:
        baseline = models.mad_baselines[target, "cpu_pct"]

        assert baseline.n_samples == 8
        assert baseline.center == pytest.approx(23.5)
        assert baseline.mad > 0


def test_zero_dispersion_mad_unavailable(training):
    models = fit_cloudlab_training(training)

    key = ("s1.host", "disk_pct")

    assert key not in models.mad_baselines
    assert models.unavailable_mad[key] == "zero_dispersion"


def test_empty_training_rejected():
    with pytest.raises(ValueError, match="Empty training"):
        fit_cloudlab_training(())


def test_missing_training_profile(training):
    subset = tuple(item for item in training if item.window.profile == "host")

    with pytest.raises(ValueError, match="Both training profiles"):
        fit_cloudlab_training(subset)


@pytest.mark.parametrize(
    "change",
    [
        {"label": "anomaly"},
        {"phase": "baseline"},
    ],
)
def test_unhealthy_training_rejected(training, change):
    invalid = replace(training[0], **change)

    with pytest.raises(ValueError, match="healthy"):
        fit_cloudlab_training((invalid, *training[1:]))


def test_invalid_quality_rejected(training):
    window = replace(
        training[0].window,
        quality="partial",
    )

    invalid = replace(training[0], window=window)

    with pytest.raises(ValueError, match="healthy"):
        fit_cloudlab_training((invalid, *training[1:]))


def test_calibrate_models(training, validation):
    fitted = fit_cloudlab_training(training)

    calibrated = calibrate_cloudlab_models(
        fitted,
        validation,
    )

    assert set(calibrated.if_thresholds) == {"host", "lab_api"}
    assert set(calibrated.mad_thresholds) == set(TARGETS)

    for result in calibrated.if_thresholds.values():
        assert isfinite(result.threshold)

    for result in calibrated.mad_thresholds.values():
        assert result.threshold > 0
        assert result.metrics.coverage == 1.0

    # Calibration must not change fitted MAD statistics.
    assert fitted.mad_baselines["s1.host", "cpu_pct"].center == pytest.approx(23.5)


def test_missing_validation_classes(training, validation):
    fitted = fit_cloudlab_training(training)

    normal_only = tuple(item for item in validation if item.label == "normal")

    with pytest.raises(ValueError, match="Missing validation classes"):
        calibrate_cloudlab_models(
            fitted,
            normal_only,
        )


def test_empty_validation_rejected(training):
    fitted = fit_cloudlab_training(training)

    with pytest.raises(ValueError, match="Empty validation"):
        calibrate_cloudlab_models(fitted, ())


def test_candidate_artifacts_verified(
    training,
    validation,
    tmp_path,
):
    import json

    from ml.src.model_artifacts import file_sha256, load_verified_model
    from ml.src.model_registry import load_model_registry
    from ml.train.prepare_cloudlab_release import publish_candidate

    fitted = fit_cloudlab_training(training)
    calibrated = calibrate_cloudlab_models(fitted, validation)

    output = tmp_path / "candidate-v1"

    provenance = {
        "dataset_version": "unit-test-fixture",
        "dataset_manifest_sha256": "a" * 64,
        "source_commit": "b" * 40,
    }

    publish_candidate(
        output,
        "test-v1",
        fitted,
        calibrated,
        provenance,
    )

    registry_path = output / "candidate-registry.json"
    registry = json.loads(registry_path.read_text())

    assert registry["status"] == "cloudlab_candidate"
    assert len(registry["isolation_forest_models"]) == 2
    assert len(registry["mad_models"]) == 2

    for entry in registry["isolation_forest_models"]:
        artifact = output / entry["artifact"]
        manifest = output / entry["manifest"]

        assert file_sha256(manifest) == entry["manifest_sha256"]

        metadata = json.loads(manifest.read_text())

        assert metadata["status"] == "cloudlab_candidate"
        assert metadata["provenance"] == provenance

        model = load_verified_model(artifact, manifest)
        assert model.model.feature_names == FEATURE_NAMES[entry["profile"]]

    assert output.stat().st_mode & 0o777 == 0o700

    for path in output.iterdir():
        assert path.stat().st_mode & 0o777 == 0o600

    with pytest.raises(ValueError, match="validated CloudLab"):
        load_model_registry(registry_path)

    from ml.src.model_registry import load_evaluation_candidate

    loaded, metadata = load_evaluation_candidate(
        registry_path,
        file_sha256(registry_path),
    )

    assert metadata == provenance
    assert set(loaded.if_models) == {"host", "lab_api"}
    assert len(loaded.mad_models) == 2

    with pytest.raises(ValueError, match="SHA-256"):
        load_evaluation_candidate(registry_path, "0" * 64)


def test_candidate_cannot_overwrite(tmp_path):
    from ml.train.prepare_cloudlab_release import publish_candidate

    output = tmp_path / "existing"
    output.mkdir()

    sentinel = output / "existing.txt"
    sentinel.write_text("preserve")

    with pytest.raises(FileExistsError):
        publish_candidate(
            output,
            "test-v1",
            None,
            None,
            {},
        )

    assert sentinel.read_text() == "preserve"


def test_failed_candidate_publication_cleanup(
    training,
    validation,
    tmp_path,
    monkeypatch,
):
    from ml.train.prepare_cloudlab_release import publish_candidate

    fitted = fit_cloudlab_training(training)
    calibrated = calibrate_cloudlab_models(fitted, validation)

    def fail(*args, **kwargs):
        raise RuntimeError("Simulated artifact failure")

    monkeypatch.setattr(
        "ml.train.prepare_cloudlab_release.load_verified_model",
        fail,
    )

    output = tmp_path / "failed-candidate"

    with pytest.raises(RuntimeError, match="Simulated"):
        publish_candidate(
            output,
            "test-v1",
            fitted,
            calibrated,
            {},
        )

    assert not output.exists()
    assert list(tmp_path.iterdir()) == []


def test_unapproved_manifest_rejected(tmp_path):
    from ml.train.prepare_cloudlab_release import load_approved_dataset

    (tmp_path / "manifest.json").write_text("{}")

    with pytest.raises(ValueError, match="SHA-256"):
        load_approved_dataset(tmp_path, "a" * 64)


@pytest.mark.parametrize(
    "scenario",
    ["healthy_variable", "cpu_pressure", None],
)
def test_candidate_training_scenario_policy(
    tmp_path,
    monkeypatch,
    scenario,
):
    import hashlib
    import json

    from ml.src.dataset_validation import VerifiedDataset
    from ml.train.prepare_cloudlab_release import load_approved_dataset

    example = make_example("s1.host", 0)

    manifest = {
        "runs": [
            {
                "run_id": example.run_id,
                "scenario": scenario,
            }
        ]
    }

    payload = json.dumps(manifest).encode()
    digest = hashlib.sha256(payload).hexdigest()

    (tmp_path / "manifest.json").write_bytes(payload)

    dataset = VerifiedDataset(
        "fixture",
        digest,
        {"train": (example,)},
    )

    monkeypatch.setattr(
        "ml.train.prepare_cloudlab_release.load_verified_dataset",
        lambda _root: dataset,
    )

    if scenario == "healthy_variable":
        assert load_approved_dataset(tmp_path, digest) is dataset
    else:
        with pytest.raises(ValueError, match="Unapproved training"):
            load_approved_dataset(tmp_path, digest)


def test_invalid_release_identifier(tmp_path):
    from ml.train.prepare_cloudlab_release import publish_candidate

    with pytest.raises(ValueError, match="Invalid release"):
        publish_candidate(
            tmp_path / "candidate",
            "../invalid",
            None,
            None,
            {},
        )


def test_scientific_anomaly_comparison(training, validation):
    from ml.eval.cloudlab_evaluation import evaluate_cloudlab_anomalies
    from ml.src.config import load_baseline_config

    fitted = fit_cloudlab_training(training)
    calibrated = calibrate_cloudlab_models(fitted, validation)

    config = load_baseline_config("ml/configs/baselines.json")

    report = evaluate_cloudlab_anomalies(
        validation,
        fitted,
        calibrated,
        config,
    )

    assert report["common_support_windows"] == len(validation)

    static = report["method_specific"]["static"]

    assert static["tp"] == 2
    assert static["tn"] == 2
    assert static["fp"] == 0
    assert static["fn"] == 0
    assert static["f1"] == pytest.approx(1.0)


def test_unavailable_mad_reported_as_unknown(training, validation):
    from ml.eval.cloudlab_evaluation import evaluate_cloudlab_anomalies
    from ml.src.config import load_baseline_config

    fitted = fit_cloudlab_training(training)
    calibrated = calibrate_cloudlab_models(fitted, validation)

    fitted = replace(fitted, mad_baselines={})

    report = evaluate_cloudlab_anomalies(
        validation,
        fitted,
        calibrated,
        load_baseline_config("ml/configs/baselines.json"),
    )

    assert report["method_specific"]["mad"]["unknown"] == len(validation)
    assert report["method_specific"]["mad"]["coverage"] == 0
    assert report["common_support_windows"] == 0


def test_false_positive_rate():
    from ml.eval.cloudlab_evaluation import summarize_anomalies

    report = summarize_anomalies(
        [0, 0, 0, 0],
        [False, False, True, None],
    )

    assert report["fp"] == 1
    assert report["tn"] == 2
    assert report["unknown"] == 1

    assert report["false_positives_per_observed_normal_hour"] == pytest.approx(20.0)


def test_episode_detection_delay():
    from ml.eval.cloudlab_evaluation import detection_delays

    examples = tuple(
        make_example("s1.host", index, anomaly=True) for index in (0, 1, 3, 5)
    )

    report = detection_delays(
        examples,
        [False, True, None, False],
    )

    assert report["detected_episodes"] == 1
    assert report["unassessable_episodes"] == 1
    assert report["missed_episodes"] == 1
    assert report["delays_s"] == [60.0]


def make_disk_sequence():
    examples = []

    for index in range(11):
        item = make_example("s1.host", index)
        metrics = dict(item.window.metrics)
        metrics["disk_pct"] = 60.0 + index * 2

        examples.append(
            replace(
                item,
                window=replace(item.window, metrics=metrics),
            )
        )

    return tuple(examples)


def test_linear_forecast_beats_persistence():
    from ml.eval.cloudlab_evaluation import evaluate_cloudlab_forecasts
    from ml.src.forecasting import ForecastConfig

    report = evaluate_cloudlab_forecasts(
        make_disk_sequence(),
        ForecastConfig(),
        partition="validation",
    )

    linear = report["linear"]["forecast_metrics"]
    persistence = report["persistence"]["forecast_metrics"]

    assert linear["evaluated"] == 1
    assert persistence["evaluated"] == 1

    assert linear["mae"] == pytest.approx(0.0)
    assert persistence["mae"] == pytest.approx(10.0)

    warning = report["linear"]["early_warning_segments"][0]

    assert warning["detected_crossings"] == 1
    assert warning["lead_times_s"] == (300.0,)


def test_forecast_does_not_cross_temporal_gap():
    from ml.eval.cloudlab_evaluation import evaluate_cloudlab_forecasts
    from ml.src.forecasting import ForecastConfig

    examples = make_disk_sequence()

    report = evaluate_cloudlab_forecasts(
        examples[:5] + examples[6:],
        ForecastConfig(),
        partition="validation",
    )

    for method in ("linear", "persistence"):
        assert report[method]["forecast_metrics"]["candidates"] == 0


def test_forecast_does_not_cross_phase_boundary():
    from ml.eval.cloudlab_evaluation import evaluate_cloudlab_forecasts
    from ml.src.forecasting import ForecastConfig

    examples = tuple(
        item
        if index < 6
        else replace(
            item,
            phase="fault",
            label="anomaly",
        )
        for index, item in enumerate(make_disk_sequence())
    )

    report = evaluate_cloudlab_forecasts(
        examples,
        ForecastConfig(),
        partition="validation",
    )

    for method in ("linear", "persistence"):
        assert report[method]["forecast_metrics"]["candidates"] == 0


def test_eda_excludes_test_partition(training, validation):
    from ml.eval.cloudlab_eda import development_eda

    report = development_eda(training, validation)

    assert set(report) == {"train", "validation"}

    host = report["train"]["s1.host"]

    assert host["windows"] == 8
    assert host["statistics"]["cpu_pct"]["mean"] == pytest.approx(23.5)
    assert host["statistics"]["disk_pct"]["constant"]
    assert host["correlations"]["disk_pct"]["cpu_pct"] is None


def test_frozen_candidate_scientific_report(training, validation, tmp_path):
    import json

    from ml.eval.evaluate_cloudlab_release import evaluate_partition
    from ml.src.config import load_baseline_config
    from ml.src.forecasting import ForecastConfig
    from ml.src.model_artifacts import file_sha256
    from ml.src.model_registry import load_evaluation_candidate
    from ml.train.prepare_cloudlab_release import publish_candidate

    fitted = fit_cloudlab_training(training)
    calibrated = calibrate_cloudlab_models(fitted, validation)

    output = tmp_path / "candidate"

    publish_candidate(
        output,
        "test-v1",
        fitted,
        calibrated,
        {
            "dataset_version": "fixture",
            "dataset_manifest_sha256": "a" * 64,
            "source_commit": "b" * 40,
        },
    )

    path = output / "candidate-registry.json"

    registry, _ = load_evaluation_candidate(path, file_sha256(path))

    report = evaluate_partition(
        validation,
        registry,
        load_baseline_config("ml/configs/baselines.json"),
        ForecastConfig(),
        scenarios={item.run_id: "cpu_pressure" for item in validation},
    )

    assert set(report["by_profile"]) == {"host", "lab_api"}
    assert set(report["by_target"]) == {"s1.host", "s3.lab-api"}
    assert set(report["by_scenario"]) == {"cpu_pressure"}

    assert report["anomalies"]["method_specific"]["static"]["tp"] == 2

    json.dumps(report, allow_nan=False)


@pytest.fixture
def promotion_case(training, validation, tmp_path):
    import json

    from ml.eval.freeze_cloudlab_selection import build_selection
    from ml.src.model_artifacts import file_sha256
    from ml.train.prepare_cloudlab_release import publish_candidate
    from ml.train.promote_cloudlab_release import CONFIG_DIR

    tmp_path.chmod(0o700)

    fitted = fit_cloudlab_training(training)
    calibrated = calibrate_cloudlab_models(fitted, validation)

    provenance = {
        "dataset_version": "promotion-test-fixture",
        "dataset_manifest_sha256": "a" * 64,
        "source_commit": "b" * 40,
        "baseline_config_sha256": file_sha256(CONFIG_DIR / "baselines.json"),
        "forecast_config_sha256": file_sha256(CONFIG_DIR / "forecast.json"),
    }

    candidate = tmp_path / "candidate"

    publish_candidate(
        candidate,
        "promotion-test-v1",
        fitted,
        calibrated,
        provenance,
    )

    candidate_path = candidate / "candidate-registry.json"

    identity = {
        "dataset_version": provenance["dataset_version"],
        "dataset_manifest_sha256": provenance["dataset_manifest_sha256"],
        "candidate_registry_sha256": file_sha256(candidate_path),
        "baseline_config_sha256": provenance["baseline_config_sha256"],
        "forecast_config_sha256": provenance["forecast_config_sha256"],
    }

    metrics = {
        "coverage": 1.0,
        "tp": 4,
        "tn": 10,
        "fp": 0,
        "fn": 0,
    }

    report = {
        **identity,
        "partition": "validation",
        "evaluation": {
            "by_profile": {
                profile: {
                    "method_specific": {
                        "isolation_forest": metrics,
                    },
                }
                for profile in ("host", "lab_api")
            },
            "disk_forecasting": {
                "linear": {
                    "forecast_metrics": {
                        "evaluated": 10,
                    },
                },
            },
        },
    }

    validation_path = tmp_path / "validation.json"
    validation_path.write_text(json.dumps(report))

    selection_path = tmp_path / "selection.json"

    selection = build_selection(
        validation_path,
        "isolation_forest",
        "isolation_forest",
        "linear",
    )

    selection_path.write_text(json.dumps(selection))

    test_path = tmp_path / "test.json"

    test_path.write_text(
        json.dumps(
            {
                **report,
                "partition": "test",
                "selected_methods": selection["selected_methods"],
                "selection_sha256": file_sha256(selection_path),
                "validation_report_sha256": file_sha256(validation_path),
            }
        )
    )

    approval_path = tmp_path / "approval.json"

    approval_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "status": "approved_for_release",
                "approved_by": "unit-test-reviewer",
                "evidence_ref": "unit-test-only",
                **identity,
                "selection_sha256": file_sha256(selection_path),
                "validation_report_sha256": file_sha256(validation_path),
                "test_report_sha256": file_sha256(test_path),
            }
        )
    )

    return {
        "candidate_path": candidate_path,
        "candidate_sha256": file_sha256(candidate_path),
        "selection_path": selection_path,
        "selection_sha256": file_sha256(selection_path),
        "validation_path": validation_path,
        "test_path": test_path,
        "approval_path": approval_path,
        "approval_sha256": file_sha256(approval_path),
        "output": tmp_path / "release",
    }


def test_promotion_preserves_models(promotion_case):
    import json

    from ml.src.model_artifacts import file_sha256
    from ml.src.model_registry import load_model_registry
    from ml.train.promote_cloudlab_release import promote_release

    candidate = promotion_case["candidate_path"]

    original = {
        path.name: file_sha256(path)
        for path in candidate.parent.iterdir()
        if path.is_file()
    }

    output = promote_release(**promotion_case)

    raw = json.loads((output / "registry.json").read_text())

    assert raw["status"] == "cloudlab_validated"

    for entry in raw["isolation_forest_models"]:
        artifact = entry["artifact"]
        manifest_path = output / entry["manifest"]

        assert file_sha256(output / artifact) == original[artifact]

        manifest = json.loads(manifest_path.read_text())

        assert manifest["status"] == "cloudlab_validated"
        assert manifest["sha256"] == original[artifact]
        assert file_sha256(manifest_path) == entry["manifest_sha256"]

    registry = load_model_registry(output / "registry.json")

    assert set(registry.if_models) == {"host", "lab_api"}
    assert len(registry.mad_models) == 2

    for name, digest in original.items():
        assert file_sha256(candidate.parent / name) == digest

    for source, name in (
        ("selection_path", "selection.json"),
        ("validation_path", "validation.json"),
        ("test_path", "test.json"),
        ("approval_path", "approval.json"),
    ):
        assert file_sha256(output / name) == file_sha256(promotion_case[source])

    assert output.stat().st_mode & 0o777 == 0o700

    for path in output.iterdir():
        assert path.stat().st_mode & 0o777 == 0o600


def test_promotion_cannot_overwrite(promotion_case):
    from ml.src.model_artifacts import file_sha256
    from ml.train.promote_cloudlab_release import promote_release

    output = promote_release(**promotion_case)
    original = file_sha256(output / "registry.json")

    with pytest.raises(FileExistsError):
        promote_release(**promotion_case)

    assert file_sha256(output / "registry.json") == original


def test_promotion_rejects_corrupted_artifact(promotion_case):
    from ml.train.promote_cloudlab_release import promote_release

    artifact = promotion_case["candidate_path"].parent / "host.joblib"

    with artifact.open("ab") as file:
        file.write(b"corrupted")

    with pytest.raises(ValueError, match="SHA-256"):
        promote_release(**promotion_case)

    assert not promotion_case["output"].exists()


def test_promotion_rejects_modified_test_report(promotion_case):
    from ml.train.promote_cloudlab_release import promote_release

    path = promotion_case["test_path"]
    path.write_text(path.read_text() + "\n")

    with pytest.raises(ValueError, match="Approval evidence mismatch"):
        promote_release(**promotion_case)

    assert not promotion_case["output"].exists()


def test_promotion_requires_explicit_approval(promotion_case):
    import json

    from ml.src.model_artifacts import file_sha256
    from ml.train.promote_cloudlab_release import promote_release

    path = promotion_case["approval_path"]
    approval = json.loads(path.read_text())
    approval["status"] = "pending"

    path.write_text(json.dumps(approval))
    promotion_case["approval_sha256"] = file_sha256(path)

    with pytest.raises(ValueError, match="Explicit release approval"):
        promote_release(**promotion_case)

    assert not promotion_case["output"].exists()


def test_promotion_cleans_failed_publication(promotion_case, monkeypatch):
    from ml.train.promote_cloudlab_release import promote_release

    def fail(_path):
        raise RuntimeError("Simulated registry validation failure")

    monkeypatch.setattr(
        "ml.train.promote_cloudlab_release.load_model_registry",
        fail,
    )

    with pytest.raises(RuntimeError, match="Simulated registry"):
        promote_release(**promotion_case)

    assert not promotion_case["output"].exists()

    assert not list(promotion_case["output"].parent.glob(".ml-release-*"))


@pytest.mark.parametrize("profile", ["host", "lab_api"])
def test_independent_profile_training(training, validation, profile):
    train = tuple(item for item in training if item.window.profile == profile)

    valid = tuple(item for item in validation if item.window.profile == profile)

    fitted = fit_cloudlab_training(
        train,
        development_profile=profile,
    )

    assert set(fitted.if_models) == {profile}

    calibrated = calibrate_cloudlab_models(fitted, valid)

    assert set(calibrated.if_thresholds) == {profile}

    assert fitted.mad_baselines
    assert calibrated.mad_thresholds


def test_development_profile_rejects_mixed_training(training):
    with pytest.raises(ValueError, match="match the development profile"):
        fit_cloudlab_training(
            training,
            development_profile="lab_api",
        )


def test_unsupported_development_profile(training):
    with pytest.raises(ValueError, match="Unsupported development profile"):
        fit_cloudlab_training(
            training,
            development_profile="unknown",
        )


def test_development_rejects_unexpected_validation_profile(training, validation):
    train = tuple(item for item in training if item.window.profile == "lab_api")

    fitted = fit_cloudlab_training(
        train,
        development_profile="lab_api",
    )

    with pytest.raises(
        ValueError,
        match="Validation profiles",
    ):
        calibrate_cloudlab_models(fitted, validation)


def test_single_profile_candidate_stays_offline(training, validation, tmp_path):
    from ml.src.model_artifacts import file_sha256
    from ml.src.model_registry import (
        load_evaluation_candidate,
        load_model_registry,
    )
    from ml.train.prepare_cloudlab_release import publish_candidate

    train = tuple(item for item in training if item.window.profile == "lab_api")

    valid = tuple(item for item in validation if item.window.profile == "lab_api")

    fitted = fit_cloudlab_training(
        train,
        development_profile="lab_api",
    )

    calibrated = calibrate_cloudlab_models(fitted, valid)

    output = tmp_path / "candidate"

    publish_candidate(
        output,
        "offline-test",
        fitted,
        calibrated,
        {
            "dataset_version": "fixture",
            "dataset_manifest_sha256": "a" * 64,
            "source_commit": "b" * 40,
        },
    )

    path = output / "candidate-registry.json"
    digest = file_sha256(path)

    registry, _ = load_evaluation_candidate(
        path,
        digest,
        profile="lab_api",
    )

    assert set(registry.if_models) == {"lab_api"}

    with pytest.raises(ValueError):
        load_evaluation_candidate(
            path,
            digest,
            profile="host",
        )

    with pytest.raises(ValueError):
        load_model_registry(path)


@pytest.mark.parametrize("profile", ["host", "lab_api"])
def test_prepare_profile_release(training, validation, profile, tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    from ml.src.model_artifacts import file_sha256
    from ml.src.model_registry import load_evaluation_candidate
    from ml.train import prepare_profile_release as preparation

    train = tuple(
        replace(item, run_id="fixture-training")
        for item in training
        if item.window.profile == profile
    )

    valid = tuple(
        replace(item, run_id="fixture-validation")
        for item in validation
        if item.window.profile == profile
    )

    manifest = {
        "dataset_version": "synthetic-development-v1",
        "partitions": {
            "test": {
                "row_count": 0,
                "run_count": 0,
                "run_ids": [],
            },
        },
        "runs": [
            {
                "run_id": "fixture-training",
                "scenario": "healthy_variable",
            },
            {
                "run_id": "fixture-validation",
                "scenario": "cpu_pressure",
            },
        ],
    }

    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest))
    digest = file_sha256(manifest_path)

    calls = []

    def guarded_loader(root, expected_sha256, *, development_only):
        assert root == tmp_path
        assert expected_sha256 == digest
        assert development_only is True

        calls.append(development_only)

        return SimpleNamespace(
            version=manifest["dataset_version"],
            manifest_sha256=digest,
            partitions={
                "train": train,
                "validation": valid,
            },
        )

    monkeypatch.setattr(
        preparation,
        "load_approved_dataset",
        guarded_loader,
    )

    args = SimpleNamespace(
        profile=profile,
        dataset=tmp_path,
        approved_manifest_sha256=digest,
        release_id="fixture-v1",
        source_commit="b" * 40,
        output_dir=tmp_path / "development",
    )

    output = preparation.run(args)

    assert calls == [True]

    candidate = output / "candidate/candidate-registry.json"

    registry, provenance = load_evaluation_candidate(
        candidate,
        file_sha256(candidate),
        profile=profile,
    )

    assert set(registry.if_models) == {profile}
    assert provenance["development_only"] is True

    report = json.loads((output / "validation.json").read_text())

    assert report["status"] == "development_only"
    assert report["partition"] == "validation"
    assert report["provenance"] == provenance

    assert set(report["evaluation"]["anomalies"]["method_specific"]) == {
        "static",
        "mad",
        "isolation_forest",
    }

    with pytest.raises(FileExistsError):
        preparation.run(args)


def test_prepare_profile_rejects_nonempty_test(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    from ml.src.model_artifacts import file_sha256
    from ml.train import prepare_profile_release as preparation

    manifest = tmp_path / "manifest.json"

    manifest.write_text(
        json.dumps(
            {
                "partitions": {
                    "test": {
                        "row_count": 10,
                        "run_count": 1,
                        "run_ids": ["reserved-fixture"],
                    },
                },
            }
        )
    )

    def forbidden_loader(*args, **kwargs):
        pytest.fail("Dataset loader must not be called")

    monkeypatch.setattr(
        preparation,
        "load_approved_dataset",
        forbidden_loader,
    )

    args = SimpleNamespace(
        profile="host",
        dataset=tmp_path,
        approved_manifest_sha256=file_sha256(manifest),
        release_id="fixture-v1",
        source_commit="b" * 40,
        output_dir=tmp_path / "development",
    )

    with pytest.raises(
        ValueError,
        match="Development-only dataset",
    ):
        preparation.run(args)

    assert not args.output_dir.exists()


@pytest.mark.parametrize("profile", ["host", "lab_api"])
def test_freeze_independent_profile_selection(training, validation, profile, tmp_path):
    import json
    from pathlib import Path
    from types import SimpleNamespace

    from ml.eval.evaluate_cloudlab_release import evaluate_partition
    from ml.eval.freeze_profile_selection import run
    from ml.src.config import load_baseline_config
    from ml.src.forecasting import load_forecast_config
    from ml.src.model_artifacts import file_sha256
    from ml.src.model_registry import load_evaluation_candidate
    from ml.train.prepare_cloudlab_release import publish_candidate

    config_dir = Path("ml/configs")

    baseline_path = config_dir / "baselines.json"
    forecast_path = config_dir / "forecast.json"

    baseline = load_baseline_config(baseline_path)
    forecast = load_forecast_config(forecast_path)

    train = tuple(item for item in training if item.window.profile == profile)

    valid = tuple(item for item in validation if item.window.profile == profile)

    if profile == "host":
        valid += tuple(
            replace(
                item,
                run_id="synthetic-disk-validation",
                window=replace(
                    item.window,
                    window_end=(item.window.window_end + timedelta(hours=3)),
                    ingested_at=(item.window.ingested_at + timedelta(hours=3)),
                ),
            )
            for item in make_disk_sequence()
        )

    fitted = fit_cloudlab_training(
        train,
        development_profile=profile,
    )

    calibrated = calibrate_cloudlab_models(
        fitted,
        valid,
    )

    provenance = {
        "dataset_version": "synthetic-v1",
        "dataset_manifest_sha256": "a" * 64,
        "source_commit": "b" * 40,
        "development_only": True,
        "profile": profile,
        "baseline_config_sha256": file_sha256(baseline_path),
        "forecast_config_sha256": file_sha256(forecast_path),
    }

    publish_candidate(
        tmp_path / "candidate",
        "fixture-v1",
        fitted,
        calibrated,
        provenance,
    )

    candidate = tmp_path / "candidate/candidate-registry.json"
    candidate_sha = file_sha256(candidate)

    registry, _ = load_evaluation_candidate(
        candidate,
        candidate_sha,
        profile=profile,
    )

    report_path = tmp_path / "validation.json"

    report_path.write_text(
        json.dumps(
            {
                "status": "development_only",
                "partition": "validation",
                "provenance": provenance,
                "evaluation": evaluate_partition(
                    valid,
                    registry,
                    baseline,
                    forecast,
                    partition="validation",
                ),
            }
        )
    )

    args = SimpleNamespace(
        profile=profile,
        method="isolation_forest",
        forecast_method=("linear" if profile == "host" else None),
        reason="Synthetic validation integration fixture",
        candidate=candidate,
        candidate_sha256=candidate_sha,
        validation_report=report_path,
        validation_report_sha256=file_sha256(report_path),
        development_manifest_sha256="a" * 64,
        output=tmp_path / "selection.json",
    )

    output = run(args)

    selection = json.loads(output.read_text())

    assert selection["profile"] == profile
    assert selection["production_approved"] is False
    assert selection["selected_method"] == "isolation_forest"

    assert selection["threshold"] == (registry.if_models[profile].threshold)

    if profile == "host":
        assert selection["selected_forecast_method"] == "linear"

    assert file_sha256(candidate) == candidate_sha
    assert output.stat().st_mode & 0o777 == 0o600

    with pytest.raises(FileExistsError):
        run(args)

    args.output = tmp_path / "invalid-selection.json"
    args.validation_report_sha256 = "0" * 64

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        run(args)

    assert not args.output.exists()
