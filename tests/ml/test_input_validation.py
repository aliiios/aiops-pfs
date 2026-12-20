from datetime import UTC, datetime

import pytest

from ml.src.input_validation import validate_feature_window


@pytest.fixture
def host_row():
    return {
        "target_id": "s3.host",
        "window_end": "2026-12-19T18:00:00Z",
        "ingested_at": "2026-12-19T18:00:20Z",
        "schema_version": 1,
        "quality": "valid",
        "cpu_pct": 20.0,
        "ram_pct": 35.0,
        "disk_pct": 50.0,
        "net_rx_Bps": 12000.0,
        "net_tx_Bps": 8000.0,
        "net_err_ps": 0.0,
        "uptime_s": 3600.0,
        "latency_ms": None,
        "err_pct": None,
        "availability": None,
        "counts": {
            "cpu_pct": 4,
            "ram_pct": 4,
            "disk_pct": 4,
            "net_rx_Bps": 4,
            "net_tx_Bps": 4,
            "net_err_ps": 4,
            "uptime_s": 4,
        },
    }


@pytest.fixture
def app_row(host_row):
    host_row["target_id"] = "s3.lab-api"

    for metric in (
        "disk_pct",
        "net_rx_Bps",
        "net_tx_Bps",
        "net_err_ps",
        "uptime_s",
    ):
        host_row[metric] = None

    host_row["latency_ms"] = 40.0
    host_row["err_pct"] = 0.0
    host_row["availability"] = 1

    host_row["counts"] = {
        "cpu_pct": 4,
        "ram_pct": 4,
        "latency_ms": 4,
        "err_pct": 4,
        "availability": 4,
    }

    return host_row


def test_valid_host(host_row):
    window = validate_feature_window(host_row)

    assert window.profile == "host"
    assert window.quality == "valid"
    assert window.metrics["disk_pct"] == 50.0
    assert window.metrics["net_err_ps"] == 0.0


def test_valid_application(app_row):
    window = validate_feature_window(app_row)

    assert window.profile == "lab_api"
    assert window.quality == "valid"
    assert window.metrics["disk_pct"] is None
    assert window.metrics["err_pct"] == 0.0


def test_three_samples_are_valid(host_row):
    host_row["counts"]["cpu_pct"] = 3

    window = validate_feature_window(host_row)

    assert window.quality == "valid"


def test_partial_window(host_row):
    host_row["counts"]["cpu_pct"] = 2
    host_row["quality"] = "partial"

    window = validate_feature_window(host_row)

    assert window.quality == "partial"


def test_no_application_traffic(app_row):
    app_row["err_pct"] = None
    app_row["counts"]["err_pct"] = 0
    app_row["quality"] = "partial"

    window = validate_feature_window(app_row)

    assert window.metrics["err_pct"] is None
    assert window.quality == "partial"


def test_missing_window(host_row):
    for metric in host_row["counts"]:
        host_row[metric] = None
        host_row["counts"][metric] = 0

    host_row["quality"] = "missing"

    window = validate_feature_window(host_row)

    assert window.quality == "missing"


def test_sql_datetime_supported(host_row):
    host_row["window_end"] = datetime(2026, 12, 19, 18, 0, tzinfo=UTC)

    window = validate_feature_window(host_row)

    assert window.window_end.tzinfo == UTC


@pytest.mark.parametrize(
    "value",
    [
        -1,
        101,
        float("nan"),
        float("inf"),
        True,
        "50",
    ],
)
def test_invalid_percentage(host_row, value):
    host_row["cpu_pct"] = value

    with pytest.raises(ValueError):
        validate_feature_window(host_row)


@pytest.mark.parametrize("value", [2, True, 1.0])
def test_invalid_availability(app_row, value):
    app_row["availability"] = value

    with pytest.raises(ValueError):
        validate_feature_window(app_row)


@pytest.mark.parametrize("count", [-1, 5, True])
def test_invalid_sample_count(host_row, count):
    host_row["counts"]["cpu_pct"] = count

    with pytest.raises(ValueError):
        validate_feature_window(host_row)


@pytest.mark.parametrize(
    "timestamp",
    [
        "2026-12-19T18:00:00",
        "2026-12-19T18:00:00+01:00",
        "2026-12-19T18:00:30Z",
        "invalid",
    ],
)
def test_invalid_timestamp(host_row, timestamp):
    host_row["window_end"] = timestamp

    with pytest.raises(ValueError):
        validate_feature_window(host_row)


@pytest.mark.parametrize("version", [0, 2, True])
def test_unsupported_version(host_row, version):
    host_row["schema_version"] = version

    with pytest.raises(ValueError):
        validate_feature_window(host_row)


def test_unknown_target(host_row):
    host_row["target_id"] = "unknown.host"

    with pytest.raises(ValueError):
        validate_feature_window(host_row)


def test_missing_field(host_row):
    del host_row["cpu_pct"]

    with pytest.raises(ValueError):
        validate_feature_window(host_row)


def test_non_applicable_metric(app_row):
    app_row["disk_pct"] = 50.0

    with pytest.raises(ValueError):
        validate_feature_window(app_row)


def test_incorrect_metric_profile(host_row):
    host_row["counts"]["latency_ms"] = 4

    with pytest.raises(ValueError):
        validate_feature_window(host_row)


def test_inconsistent_value_and_count(host_row):
    host_row["cpu_pct"] = None

    with pytest.raises(ValueError):
        validate_feature_window(host_row)


def test_inconsistent_quality(host_row):
    host_row["counts"]["cpu_pct"] = 1

    with pytest.raises(ValueError):
        validate_feature_window(host_row)


def test_invalid_object():
    with pytest.raises(TypeError):
        validate_feature_window([])
