import json
from dataclasses import replace
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from ml.src.config import load_baseline_config
from ml.src.inference import infer_static
from ml.src.input_validation import (
    ALL_METRICS,
    HOST_METRICS,
    LAB_API_METRICS,
)

ROOT = Path(__file__).resolve().parents[2]

CONFIG = load_baseline_config(ROOT / "ml/configs/baselines.json")

VALIDATOR = Draft202012Validator(
    json.loads((ROOT / "contracts/result.schema.json").read_text()),
    format_checker=Draft202012Validator.FORMAT_CHECKER,
)


def make_row(target_id="s3.host"):
    row = dict.fromkeys(ALL_METRICS)

    if target_id == "s3.lab-api":
        applicable = LAB_API_METRICS
    else:
        applicable = HOST_METRICS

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


@pytest.mark.parametrize(
    ("cpu", "disk", "expected"),
    [
        (20.0, 35.0, [False, False]),
        (80.0, 80.0, [True, True]),
        (95.0, 30.0, [True, False]),
    ],
)
def test_host_static_inference(cpu, disk, expected):
    row = make_row()
    row["cpu_pct"] = cpu
    row["disk_pct"] = disk

    results = infer_static(row, CONFIG)

    assert len(results) == 2

    assert [r["is_anomaly"] for r in results] == expected

    for result in results:
        VALIDATOR.validate(result)


def test_application_has_no_disk_result():
    results = infer_static(
        make_row("s3.lab-api"),
        CONFIG,
    )

    assert len(results) == 1
    assert results[0]["metric"] == "cpu_pct"

    VALIDATOR.validate(results[0])


@pytest.mark.parametrize("quality", ["partial", "missing"])
def test_unknown_quality(quality):
    row = make_row()

    if quality == "partial":
        row["ram_pct"] = None
        row["counts"]["ram_pct"] = 0
    else:
        for name in row["counts"]:
            row[name] = None
            row["counts"][name] = 0

    row["quality"] = quality

    results = infer_static(row, CONFIG)

    for result in results:
        assert result["quality"] == quality
        assert result["score"] is None
        assert result["is_anomaly"] is None

        VALIDATOR.validate(result)


def test_deterministic_inference():
    row = make_row()

    assert infer_static(row, CONFIG) == infer_static(row, CONFIG)


def test_invalid_window_rejected():
    row = make_row()
    row["cpu_pct"] = 150.0

    with pytest.raises(ValueError):
        infer_static(row, CONFIG)


def test_configurable_threshold():
    config = replace(
        CONFIG,
        cpu_threshold_pct=50.0,
        version="static-test-v2",
    )

    row = make_row()
    row["cpu_pct"] = 60.0

    results = infer_static(row, config)

    assert results[0]["score"] == 10.0
    assert results[0]["is_anomaly"] is True
    assert results[0]["model_version"] == "static-test-v2"

    VALIDATOR.validate(results[0])
