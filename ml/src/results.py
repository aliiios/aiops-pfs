import json
from datetime import timedelta
from math import isfinite
from numbers import Real
from uuid import NAMESPACE_URL, uuid5

from ml.src.input_validation import FeatureWindow

QUALITY_RANK = {
    "missing": 0,
    "partial": 1,
    "valid": 2,
}


def _number(value, name):
    """Convert a finite number into a JSON-compatible float."""
    if value is None:
        return None

    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"{name} must be numeric")

    try:
        value = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} is too large") from exc

    if not isfinite(value):
        raise ValueError(f"{name} must be finite")

    return value


def _result_quality(window, quality):
    """Allow result quality to degrade, but never improve."""
    result = window.quality if quality is None else quality

    if result not in QUALITY_RANK:
        raise ValueError("Invalid result quality")

    if QUALITY_RANK[result] > QUALITY_RANK[window.quality]:
        raise ValueError("Cannot upgrade input quality")

    return result


def _base_result(
    window,
    *,
    kind,
    metric,
    method,
    unit,
    model_version,
    horizon_s,
    quality,
):
    for name, value in {
        "metric": metric,
        "method": method,
        "unit": unit,
        "model_version": model_version,
    }.items():
        if not isinstance(value, str):
            raise TypeError(f"{name} must be a string")

        if not value.strip():
            raise ValueError(f"{name} must not be empty")

    window_end = window.window_end.isoformat().replace("+00:00", "Z")

    future_ts = (
        (window.window_end + timedelta(seconds=horizon_s))
        .isoformat()
        .replace("+00:00", "Z")
    )

    identity = json.dumps(
        [
            window.target_id,
            window_end,
            kind,
            metric,
            method,
            model_version,
            horizon_s,
        ]
    )

    result_id = str(
        uuid5(
            NAMESPACE_URL,
            "aiops-pfs/analysis-result/v1:" + identity,
        )
    )

    return {
        "result_id": result_id,
        "target_id": window.target_id,
        "window_end": window_end,
        "future_ts": future_ts,
        "kind": kind,
        "metric": metric,
        "method": method,
        "score": None,
        "threshold": None,
        "value": None,
        "unit": unit,
        "horizon_s": horizon_s,
        "eta_s": None,
        "model_version": model_version,
        "quality": _result_quality(window, quality),
        "is_anomaly": None,
        "breach_predicted": None,
    }


def build_anomaly_result(
    window: FeatureWindow,
    *,
    metric: str,
    method: str,
    unit: str,
    model_version: str,
    score: float | None,
    threshold: float | None,
    quality: str | None = None,
) -> dict:
    """Build an anomaly result compatible with contract v1."""
    result = _base_result(
        window,
        kind="anomaly",
        metric=metric,
        method=method,
        unit=unit,
        model_version=model_version,
        horizon_s=0,
        quality=quality,
    )

    score = _number(score, "score")
    threshold = _number(threshold, "threshold")

    if result["quality"] == "valid":
        if score is None or threshold is None:
            raise ValueError("Valid anomaly requires score and threshold")

        result["score"] = score
        result["is_anomaly"] = score >= threshold

    elif score is not None:
        raise ValueError("Unknown anomaly cannot contain a score")

    result["threshold"] = threshold

    return result


def build_forecast_result(
    window: FeatureWindow,
    *,
    method: str,
    model_version: str,
    value: float | None,
    threshold: float | None,
    eta_s: float | None = None,
    quality: str | None = None,
) -> dict:
    """Build a five-minute disk forecast compatible with v1."""
    if window.profile != "host":
        raise ValueError("Disk forecasting requires a host profile")

    result = _base_result(
        window,
        kind="forecast",
        metric="disk_pct",
        method=method,
        unit="pct",
        model_version=model_version,
        horizon_s=300,
        quality=quality,
    )

    value = _number(value, "value")
    threshold = _number(threshold, "threshold")
    eta_s = _number(eta_s, "eta_s")

    for name, number in {
        "value": value,
        "threshold": threshold,
    }.items():
        if number is not None and not 0 <= number <= 100:
            raise ValueError(f"{name} must be between 0 and 100")

    if eta_s is not None and eta_s < 0:
        raise ValueError("ETA must be non-negative")

    if result["quality"] == "valid":
        if value is None or threshold is None:
            raise ValueError("Valid forecast requires value and threshold")

        result["value"] = value
        result["eta_s"] = eta_s
        result["breach_predicted"] = value >= threshold

    elif value is not None or eta_s is not None:
        raise ValueError("Unknown forecast cannot contain value or ETA")

    result["threshold"] = threshold

    return result
