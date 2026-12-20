from collections.abc import Mapping

from ml.src.baselines import threshold_score
from ml.src.config import BaselineConfig
from ml.src.input_validation import validate_feature_window
from ml.src.results import build_anomaly_result


def infer_static(
    row: Mapping[str, object],
    config: BaselineConfig,
) -> list[dict]:
    """Validate a feature window and produce static anomaly results."""
    window = validate_feature_window(row)

    thresholds = {
        "cpu_pct": config.cpu_threshold_pct,
    }

    if window.profile == "host":
        thresholds["disk_pct"] = config.disk_threshold_pct

    results = []

    for metric, limit in thresholds.items():
        score = None

        if window.quality == "valid":
            score = threshold_score(
                window.metrics[metric],
                threshold=limit,
            )

        result = build_anomaly_result(
            window,
            metric=metric,
            method="static",
            unit="pct",
            model_version=config.version,
            score=score,
            threshold=0.0,
        )

        results.append(result)

    return results
