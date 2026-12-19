import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from ml.src.forecast_inference import infer_forecast
from ml.src.forecasting import ForecastConfig
from ml.src.input_validation import (
    ALL_METRICS,
    HOST_METRICS,
    LAB_API_METRICS,
)

ROOT = Path(__file__).resolve().parents[2]

CONFIG = ForecastConfig()

VERSION = "forecast-dev-v1"

VALIDATOR = Draft202012Validator(
    json.loads((ROOT / "contracts/result.schema.json").read_text()),
    format_checker=Draft202012Validator.FORMAT_CHECKER,
)


def make_row(
    minutes_ago=0,
    disk=75.0,
    target="s3.host",
    quality="valid",
):
    end = datetime(2026, 12, 19, 18, 0, tzinfo=UTC)
    end -= timedelta(minutes=minutes_ago)

    row = dict.fromkeys(ALL_METRICS)

    applicable = LAB_API_METRICS if target == "s3.lab-api" else HOST_METRICS

    for metric in applicable:
        row[metric] = 20.0

    if target == "s3.lab-api":
        row["availability"] = 1
    else:
        row["disk_pct"] = disk

    counts = dict.fromkeys(applicable, 4)

    if quality == "partial":
        row["ram_pct"] = None
        counts["ram_pct"] = 0

    elif quality == "missing":
        for metric in applicable:
            row[metric] = None
            counts[metric] = 0

    row.update(
        {
            "target_id": target,
            "window_end": end,
            "ingested_at": end + timedelta(seconds=20),
            "schema_version": 1,
            "quality": quality,
            "counts": counts,
        }
    )

    return row


def make_history():
    return [
        make_row(
            minutes_ago=offset,
            disk=75.0 - 2 * offset,
        )
        for offset in range(5, 0, -1)
    ]


def run_forecast(row, history):
    results = infer_forecast(
        row,
        history,
        CONFIG,
        model_version=VERSION,
    )

    for result in results:
        VALIDATOR.validate(result)

    return results


def test_valid_forecasts():
    persistence, linear = run_forecast(
        make_row(),
        make_history(),
    )

    assert persistence["method"] == "persistence"
    assert persistence["value"] == 75.0
    assert persistence["breach_predicted"] is False
    assert persistence["eta_s"] is None

    assert linear["method"] == "linear"
    assert linear["value"] == pytest.approx(85.0)
    assert linear["breach_predicted"] is True
    assert linear["eta_s"] == pytest.approx(150.0)

    for result in (persistence, linear):
        assert result["quality"] == "valid"
        assert result["horizon_s"] == 300
        assert result["future_ts"] == "2026-12-19T18:05:00Z"
        assert result["model_version"] == VERSION
        assert result["is_anomaly"] is None


def test_deterministic_history_order():
    row = make_row()
    history = make_history()

    assert run_forecast(row, history) == run_forecast(
        row,
        list(reversed(history)),
    )


def test_only_recent_history_used():
    row = make_row()
    history = make_history()

    older = make_row(minutes_ago=10, disk=10.0)

    assert run_forecast(row, history) == run_forecast(
        row,
        [older, *history],
    )


def assert_unknown(results, quality):
    assert len(results) == 2

    for result in results:
        assert result["quality"] == quality
        assert result["value"] is None
        assert result["eta_s"] is None
        assert result["breach_predicted"] is None


def test_insufficient_history():
    assert_unknown(
        run_forecast(make_row(), []),
        "partial",
    )


def test_history_gap():
    history = make_history()
    history[0] = make_row(minutes_ago=6)

    assert_unknown(
        run_forecast(make_row(), history),
        "partial",
    )


@pytest.mark.parametrize("quality", ["partial", "missing"])
def test_invalid_historical_quality(quality):
    history = make_history()
    history[0] = make_row(
        minutes_ago=5,
        quality=quality,
    )

    assert_unknown(
        run_forecast(make_row(), history),
        "partial",
    )


@pytest.mark.parametrize("quality", ["partial", "missing"])
def test_current_quality_preserved(quality):
    assert_unknown(
        run_forecast(
            make_row(quality=quality),
            make_history(),
        ),
        quality,
    )


def test_cross_target_history_rejected():
    history = make_history()
    history[0] = make_row(
        minutes_ago=5,
        target="s1.host",
    )

    with pytest.raises(ValueError, match="another target"):
        run_forecast(make_row(), history)


@pytest.mark.parametrize("minutes_ago", [0, -1])
def test_non_historical_window_rejected(minutes_ago):
    with pytest.raises(ValueError, match="must precede"):
        run_forecast(
            make_row(),
            [make_row(minutes_ago=minutes_ago)],
        )


def test_duplicate_history_rejected():
    history = make_history()

    with pytest.raises(ValueError, match="Duplicate"):
        run_forecast(
            make_row(),
            [*history, history[0]],
        )


def test_application_not_applicable():
    assert (
        run_forecast(
            make_row(target="s3.lab-api"),
            [],
        )
        == []
    )


def test_threshold_equality():
    history = [
        make_row(
            minutes_ago=offset,
            disk=75.0 - offset,
        )
        for offset in range(5, 0, -1)
    ]

    _, linear = run_forecast(make_row(), history)

    assert linear["value"] == pytest.approx(80.0)
    assert linear["breach_predicted"] is True
    assert linear["eta_s"] == pytest.approx(300.0)
