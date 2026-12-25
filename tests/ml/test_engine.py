import json
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest
from jsonschema import Draft202012Validator

from ml.src.config import load_baseline_config
from ml.src.engine import InferenceEngine
from ml.src.feature_extraction import feature_names_for_profile
from ml.src.forecasting import load_forecast_config
from ml.src.if_inference import IFModelSpec
from ml.src.isolation_forest import fit_isolation_forest
from ml.src.mad_inference import MADModelSpec
from ml.src.robust_baseline import fit_mad

ROOT = Path(__file__).resolve().parents[2]

VALIDATOR = Draft202012Validator(
    json.loads((ROOT / "contracts/result.schema.json").read_text()),
    format_checker=Draft202012Validator.FORMAT_CHECKER,
)


def load_row(name):
    path = ROOT / "contracts/fixtures/sql" / name
    return json.loads(path.read_text())


def host_row():
    return load_row("feature_host.json")


def application_row():
    return load_row("feature_lab_api.json")


def make_history(row):
    end = datetime.fromisoformat(row["window_end"])
    ingested = datetime.fromisoformat(row["ingested_at"])

    history = []

    for offset in range(5, 0, -1):
        item = deepcopy(row)

        item["window_end"] = end - timedelta(minutes=offset)
        item["ingested_at"] = ingested - timedelta(minutes=offset)

        history.append(item)

    return history


@pytest.fixture(scope="module")
def engine():
    host_training = pd.DataFrame(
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

    app_training = pd.DataFrame(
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

    mad = MADModelSpec(
        model_version="mad-engine-test-v1",
        threshold=3.5,
        baseline=fit_mad([10, 15, 20, 25, 30]),
    )

    return InferenceEngine(
        baseline_config=load_baseline_config(ROOT / "ml/configs/baselines.json"),
        forecast_config=load_forecast_config(ROOT / "ml/configs/forecast.json"),
        forecast_model_version="forecast-dev-v1",
        mad_models={
            ("s3.host", "cpu_pct"): mad,
            ("s3.host", "disk_pct"): mad,
            ("s3.lab-api", "cpu_pct"): mad,
        },
        if_models={
            "host": IFModelSpec(
                model_version="if-host-engine-test-v1",
                threshold=0.0,
                model=fit_isolation_forest(host_training),
            ),
            "lab_api": IFModelSpec(
                model_version="if-app-engine-test-v1",
                threshold=0.0,
                model=fit_isolation_forest(app_training),
            ),
        },
    )


def validate_results(results):
    identifiers = set()

    for result in results:
        VALIDATOR.validate(result)

        assert result["result_id"] not in identifiers

        identifiers.add(result["result_id"])


def test_host_all_methods(engine):
    row = host_row()

    results = engine.infer(
        row,
        make_history(row),
    )

    assert len(results) == 7

    assert {r["method"] for r in results} == {
        "static",
        "mad",
        "isolation_forest",
        "persistence",
        "linear",
    }

    assert all(r["quality"] == "valid" for r in results)
    assert all(r["target_id"] == "s3.host" for r in results)

    validate_results(results)


def test_application_methods(engine):
    results = engine.infer(application_row())

    assert len(results) == 3

    assert {r["method"] for r in results} == {
        "static",
        "mad",
        "isolation_forest",
    }

    assert all(r["metric"] != "disk_pct" for r in results)

    validate_results(results)


@pytest.mark.parametrize("quality", ["partial", "missing"])
def test_incomplete_input(engine, quality):
    row = host_row()
    history = make_history(row)

    if quality == "partial":
        row["ram_pct"] = None
        row["counts"]["ram_pct"] = 0
    else:
        for metric in row["counts"]:
            row[metric] = None
            row["counts"][metric] = 0

    row["quality"] = quality

    results = engine.infer(row, history)

    assert len(results) == 7

    for result in results:
        assert result["quality"] == quality
        assert result["score"] is None
        assert result["value"] is None
        assert result["is_anomaly"] is None
        assert result["breach_predicted"] is None

    validate_results(results)


def test_insufficient_forecast_history(engine):
    results = engine.infer(host_row())

    for result in results:
        if result["kind"] == "forecast":
            assert result["quality"] == "partial"
        else:
            assert result["quality"] == "valid"

    validate_results(results)


def test_unregistered_models(engine):
    configured = replace(
        engine,
        mad_models={},
        if_models={},
    )

    row = host_row()

    results = configured.infer(row, make_history(row))

    assert len(results) == 4

    assert {r["method"] for r in results} == {
        "static",
        "persistence",
        "linear",
    }

    validate_results(results)


def test_unavailable_registered_models(engine):
    configured = replace(
        engine,
        mad_models={
            key: replace(spec, baseline=None) for key, spec in engine.mad_models.items()
        },
        if_models={
            key: replace(spec, model=None) for key, spec in engine.if_models.items()
        },
    )

    row = host_row()
    results = configured.infer(row, make_history(row))

    assert len(results) == 7

    for result in results:
        if result["method"] in ("mad", "isolation_forest"):
            assert result["quality"] == "partial"
            assert result["is_anomaly"] is None

    validate_results(results)


def test_deterministic_engine(engine):
    row = host_row()
    history = make_history(row)

    assert engine.infer(row, history) == engine.infer(
        row,
        list(reversed(history)),
    )


def test_invalid_history_rejected(engine):
    row = host_row()

    with pytest.raises(ValueError, match="another target"):
        engine.infer(row, [application_row()])


def test_invalid_input_rejected(engine):
    row = host_row()
    row["cpu_pct"] = 150.0

    with pytest.raises(ValueError):
        engine.infer(row)
