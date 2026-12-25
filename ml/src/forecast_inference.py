from collections.abc import Mapping, Sequence

from ml.src.forecasting import (
    DiskObservation,
    ForecastConfig,
    forecast_disk,
)
from ml.src.input_validation import validate_feature_window
from ml.src.results import build_forecast_result


def infer_forecast(
    row: Mapping[str, object],
    history: Sequence[Mapping[str, object]],
    config: ForecastConfig,
    *,
    model_version: str,
) -> list[dict]:
    """Generate contract-compliant disk forecasts."""
    window = validate_feature_window(row)

    if window.profile != "host":
        return []

    previous = []
    seen = set()

    for item in history:
        historical = validate_feature_window(item)

        if historical.target_id != window.target_id:
            raise ValueError("History contains another target")

        if historical.window_end >= window.window_end:
            raise ValueError("History must precede current window")

        if historical.window_end in seen:
            raise ValueError("Duplicate historical window")

        seen.add(historical.window_end)
        previous.append(historical)

    previous.sort(key=lambda item: item.window_end)

    recent = previous[-(config.history_samples - 1) :]
    recent.append(window)

    observations = [
        DiskObservation(
            timestamp=item.window_end,
            value=item.metrics["disk_pct"],
            quality_ok=item.quality == "valid",
        )
        for item in recent
    ]

    results = []

    for method in ("persistence", "linear"):
        prediction = forecast_disk(
            observations,
            method=method,
            config=config,
        )

        quality = window.quality
        value = None
        eta = None

        if quality == "valid":
            if prediction.quality == "valid":
                value = prediction.value
                eta = prediction.eta_s
            else:
                quality = "partial"

        results.append(
            build_forecast_result(
                window,
                method=method,
                model_version=model_version,
                value=value,
                threshold=config.threshold_pct,
                eta_s=eta,
                quality=quality,
            )
        )

    return results
