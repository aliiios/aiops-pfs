import json
from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest
from jsonschema import Draft202012Validator

from ml.src.feature_extraction import (
    extract_feature_vector,
    feature_names_for_profile,
)
from ml.src.if_inference import (
    IFModelSpec,
    infer_isolation_forest,
)
from ml.src.input_validation import (
    ALL_METRICS,
    HOST_METRICS,
    LAB_API_METRICS,
    validate_feature_window,
)
from ml.src.isolation_forest import fit_isolation_forest

ROOT = Path(__file__).resolve().parents[2]

VALIDATOR = Draft202012Validator(
    json.loads((ROOT / "contracts/result.schema.json").read_text()),
    format_checker=Draft202012Validator.FORMAT_CHECKER,
)


def make_row(target_id="s3.host"):
    row = dict.fromkeys(ALL_METRICS)

    applicable = LAB_API_METRICS if target_id == "s3.lab-api" else HOST_METRICS

    for name in applicable:
        row[name] = 20.0

    if target_id == "s3.lab-api":
        row["availability"] = 1

    row.update(
        {
            "target_id": target_id,
            "window_end": "2026-12-19T18:00:00Z",
            "ingested_at": "2026-12-19T18:00:20Z",
            "schema_version": 1,
            "quality": "valid",
            "counts": dict.fromkeys(applicable, 4),
        }
    )

    return row


@pytest.fixture(scope="module")
def models():
    host = pd.DataFrame(
        [
            (
                20.0 + i,
                30.0 + i,
                40.0 + i / 2,
                1000.0 + i * 20,
                500.0 + i * 10,
                0.0,
            )
            for i in range(20)
        ],
        columns=feature_names_for_profile("host"),
    )

    application = pd.DataFrame(
        [
            (
                10.0 + i / 2,
                20.0 + i / 3,
                30.0 + i,
                0.0,
                1.0,
            )
            for i in range(20)
        ],
        columns=feature_names_for_profile("lab_api"),
    )

    return {
        "host": IFModelSpec(
            model_version="if-host-test-v1",
            threshold=0.0,
            model=fit_isolation_forest(host),
        ),
        "lab_api": IFModelSpec(
            model_version="if-api-test-v1",
            threshold=0.0,
            model=fit_isolation_forest(application),
        ),
    }


@pytest.mark.parametrize(
    ("target_id", "profile"),
    [
        ("s3.host", "host"),
        ("s3.lab-api", "lab_api"),
    ],
)
def test_profile_inference(target_id, profile, models):
    row = make_row(target_id)

    result = infer_isolation_forest(row, models)[0]

    vector = extract_feature_vector(validate_feature_window(row))

    features = pd.DataFrame(
        [vector.values],
        columns=list(vector.names),
    )

    expected = models[profile].model.score_windows(
        features,
        quality_ok=[True],
    )[0]

    assert result["score"] == pytest.approx(expected)
    assert result["is_anomaly"] is (expected >= 0.0)
    assert result["metric"] == "multivariate"
    assert result["method"] == "isolation_forest"

    VALIDATOR.validate(result)


def test_threshold_equality(models):
    row = make_row()

    original = infer_isolation_forest(row, models)[0]

    configured = replace(
        models["host"],
        threshold=original["score"],
        model_version="if-threshold-test-v2",
    )

    result = infer_isolation_forest(
        row,
        {"host": configured},
    )[0]

    assert result["is_anomaly"] is True


def test_negative_threshold(models):
    configured = replace(
        models["host"],
        threshold=-0.1,
    )

    result = infer_isolation_forest(
        make_row(),
        {"host": configured},
    )[0]

    assert result["threshold"] == -0.1

    VALIDATOR.validate(result)


def test_two_feature_model_rejected():
    old_model = fit_isolation_forest(
        pd.DataFrame(
            {
                "cpu_pct": [18, 19, 20, 21, 22],
                "disk_pct": [40, 41, 42, 43, 44],
            }
        )
    )

    spec = IFModelSpec(
        model_version="legacy-two-feature-model",
        threshold=0.0,
        model=old_model,
    )

    with pytest.raises(ValueError):
        infer_isolation_forest(
            make_row(),
            {"host": spec},
        )


def test_wrong_feature_order(models):
    spec = models["host"]

    incorrect_model = replace(
        spec.model,
        feature_names=tuple(reversed(spec.model.feature_names)),
    )

    with pytest.raises(ValueError):
        infer_isolation_forest(
            make_row(),
            {
                "host": replace(
                    spec,
                    model=incorrect_model,
                )
            },
        )


def test_wrong_profile_model(models):
    with pytest.raises(ValueError):
        infer_isolation_forest(
            make_row("s3.lab-api"),
            {"lab_api": models["host"]},
        )


def test_unavailable_model():
    spec = IFModelSpec(
        model_version="if-unavailable-test-v1",
        threshold=0.0,
        model=None,
    )

    result = infer_isolation_forest(
        make_row(),
        {"host": spec},
    )[0]

    assert result["quality"] == "partial"
    assert result["score"] is None
    assert result["is_anomaly"] is None

    VALIDATOR.validate(result)


@pytest.mark.parametrize("quality", ["partial", "missing"])
def test_unknown_quality(quality, models):
    row = make_row()

    if quality == "partial":
        row["ram_pct"] = None
        row["counts"]["ram_pct"] = 0
    else:
        for name in row["counts"]:
            row[name] = None
            row["counts"][name] = 0

    row["quality"] = quality

    result = infer_isolation_forest(row, models)[0]

    assert result["quality"] == quality
    assert result["score"] is None
    assert result["is_anomaly"] is None

    VALIDATOR.validate(result)


def test_unregistered_model():
    assert infer_isolation_forest(make_row(), {}) == []


@pytest.mark.parametrize(
    "threshold",
    [float("nan"), float("inf"), float("-inf")],
)
def test_invalid_threshold(threshold):
    with pytest.raises(ValueError):
        IFModelSpec(
            model_version="invalid-test-model",
            threshold=threshold,
            model=None,
        )


def test_deterministic_result(models):
    row = make_row()

    assert infer_isolation_forest(row, models) == infer_isolation_forest(row, models)
