from numbers import Real


def _valid_percentage(value: object) -> bool:
    """Return whether a value is a valid utilization percentage."""
    return isinstance(value, Real) and not isinstance(value, bool) and 0 <= value <= 100


def threshold_score(
    value: float | None,
    *,
    threshold: float,
) -> float | None:
    """Return the distance above the threshold in percentage points."""
    if not _valid_percentage(threshold):
        raise ValueError("Threshold must be between 0 and 100")

    if not _valid_percentage(value):
        return None

    return float(value) - float(threshold)


def threshold_alert(
    value: float | None,
    *,
    threshold: float,
) -> bool | None:
    """Return True for anomaly, False for normal, None for unknown."""
    score = threshold_score(value, threshold=threshold)

    if score is None:
        return None

    return score >= 0
