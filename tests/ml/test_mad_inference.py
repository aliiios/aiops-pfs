import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from ml.src.input_validation import (
    ALL_METRICS,
    HOST_METRICS,
    LAB_API_METRICS,
)
from ml.src.mad_inference import MADModelSpec, infer_mad
from ml.src.robust_baseline import fit_mad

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


def make_spec():
    return MADModelSpec(
        model_version="mad-synthetic-test-v1",
        threshold=3.5,
        baseline=fit_mad([18, 19, 20, 21, 22]),
    )


@pytest.mark.parametrize(
    ("cpu", "expected"),
    [
        (20.0, False),
        (95.0, True),
    ],
)
def test_mad_decision(cpu, expected):
    row = make_row()
    row["cpu_pct"] = cpu

    results = infer_mad(
        row,
        {("s3.host", "cpu_pct"): make_spec()},
    )

    assert len(results) == 1
    assert results[0]["is_anomaly"] is expected
    assert results[0]["method"] == "mad"

    VALIDATOR.validate(results[0])


def test_model_specific_to_target():
    results = infer_mad(
        make_row(),
        {
            ("s1.host", "cpu_pct"): make_spec(),
            ("s3.host", "disk_pct"): make_spec(),
        },
    )

    assert len(results) == 1
    assert results[0]["target_id"] == "s3.host"
    assert results[0]["metric"] == "disk_pct"

    VALIDATOR.validate(results[0])


def test_application_cpu():
    results = infer_mad(
        make_row("s3.lab-api"),
        {("s3.lab-api", "cpu_pct"): make_spec()},
    )

    assert len(results) == 1
    assert results[0]["is_anomaly"] is False

    VALIDATOR.validate(results[0])


def test_application_disk_rejected():
    with pytest.raises(ValueError):
        infer_mad(
            make_row("s3.lab-api"),
            {("s3.lab-api", "disk_pct"): make_spec()},
        )


@pytest.mark.parametrize(
    "baseline",
    [
        None,
        fit_mad([20, 20, 20, 20, 20]),
    ],
)
def test_unavailable_mad_score(baseline):
    spec = MADModelSpec(
        model_version="mad-test-v1",
        threshold=3.5,
        baseline=baseline,
    )

    result = infer_mad(
        make_row(),
        {("s3.host", "cpu_pct"): spec},
    )[0]

    assert result["quality"] == "partial"
    assert result["score"] is None
    assert result["is_anomaly"] is None

    VALIDATOR.validate(result)


@pytest.mark.parametrize("quality", ["partial", "missing"])
def test_input_quality_preserved(quality):
    row = make_row()

    if quality == "partial":
        row["ram_pct"] = None
        row["counts"]["ram_pct"] = 0
    else:
        for name in row["counts"]:
            row[name] = None
            row["counts"][name] = 0

    row["quality"] = quality

    result = infer_mad(
        row,
        {("s3.host", "cpu_pct"): make_spec()},
    )[0]

    assert result["quality"] == quality
    assert result["score"] is None
    assert result["is_anomaly"] is None

    VALIDATOR.validate(result)


def test_unregistered_model():
    assert infer_mad(make_row(), {}) == []


@pytest.mark.parametrize(
    "threshold",
    [0.0, -1.0, float("nan"), float("inf")],
)
def test_invalid_threshold(threshold):
    with pytest.raises(ValueError):
        MADModelSpec(
            model_version="mad-test-v1",
            threshold=threshold,
            baseline=None,
        )


def test_deterministic_mad_result():
    row = make_row()
    models = {
        ("s3.host", "cpu_pct"): make_spec(),
    }

    assert infer_mad(row, models) == infer_mad(row, models)
