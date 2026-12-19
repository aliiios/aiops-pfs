import pytest

from ml.src.feature_extraction import (
    extract_feature_vector,
    feature_names_for_profile,
)
from ml.src.input_validation import (
    ALL_METRICS,
    validate_feature_window,
)


def make_row(target_id="s3.host"):
    row = dict.fromkeys(ALL_METRICS)

    if target_id == "s3.lab-api":
        metrics = {
            "cpu_pct": 12.5,
            "ram_pct": 18.3,
            "latency_ms": 45.2,
            "err_pct": 0.0,
            "availability": 1,
        }
    else:
        metrics = {
            "cpu_pct": 25.0,
            "ram_pct": 30.0,
            "disk_pct": 35.8,
            "net_rx_Bps": 1000.0,
            "net_tx_Bps": 2000.0,
            "net_err_ps": 0.0,
            "uptime_s": 3600.0,
        }

    row.update(metrics)

    row.update(
        {
            "target_id": target_id,
            "window_end": "2026-12-19T18:00:00Z",
            "ingested_at": "2026-12-19T18:00:20Z",
            "schema_version": 1,
            "quality": "valid",
            "counts": dict.fromkeys(metrics, 4),
        }
    )

    return row


@pytest.mark.parametrize(
    "target_id",
    ["s1.host", "s2.host", "s3.host"],
)
def test_host_features(target_id):
    window = validate_feature_window(make_row(target_id))
    vector = extract_feature_vector(window)

    assert vector.profile == "host"
    assert vector.names == (
        "cpu_pct",
        "ram_pct",
        "disk_pct",
        "net_rx_Bps",
        "net_tx_Bps",
        "net_err_ps",
    )
    assert vector.values == (25.0, 30.0, 35.8, 1000.0, 2000.0, 0.0)


def test_application_features():
    window = validate_feature_window(make_row("s3.lab-api"))
    vector = extract_feature_vector(window)

    assert vector.profile == "lab_api"
    assert vector.names == (
        "cpu_pct",
        "ram_pct",
        "latency_ms",
        "err_pct",
        "availability",
    )
    assert vector.values == (12.5, 18.3, 45.2, 0.0, 1.0)


def test_application_unavailable():
    row = make_row("s3.lab-api")
    row["availability"] = 0

    vector = extract_feature_vector(validate_feature_window(row))

    assert vector.values[-1] == 0.0


def test_partial_window():
    row = make_row()
    row["cpu_pct"] = None
    row["counts"]["cpu_pct"] = 0
    row["quality"] = "partial"

    assert extract_feature_vector(validate_feature_window(row)) is None


def test_missing_window():
    row = make_row()

    for name in row["counts"]:
        row[name] = None
        row["counts"][name] = 0

    row["quality"] = "missing"

    assert extract_feature_vector(validate_feature_window(row)) is None


def test_unknown_profile():
    with pytest.raises(ValueError):
        feature_names_for_profile("unknown")


def test_feature_order_is_deterministic():
    row = make_row()
    reversed_row = dict(reversed(list(row.items())))

    original = extract_feature_vector(validate_feature_window(row))
    reordered = extract_feature_vector(validate_feature_window(reversed_row))

    assert original == reordered
