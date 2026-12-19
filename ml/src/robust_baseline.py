from collections.abc import Iterable
from dataclasses import dataclass
from math import isfinite
from numbers import Real
from statistics import median

MAD_SCALE = 0.6744897501960817


def _finite_number(value: object) -> float | None:
    """Convert a valid real observation to a finite float."""
    if not isinstance(value, Real) or isinstance(value, bool):
        return None

    try:
        number = float(value)
    except OverflowError:
        return None

    return number if isfinite(number) else None


@dataclass(frozen=True)
class MADBaseline:
    center: float
    mad: float
    n_samples: int

    def score(self, value: float | None) -> float | None:
        """Calculate the absolute modified Z-score."""
        number = _finite_number(value)

        if number is None or self.mad <= 0:
            return None

        result = MAD_SCALE * abs(number - self.center) / self.mad

        return result if isfinite(result) else None

    def alert(
        self,
        value: float | None,
        *,
        threshold: float,
    ) -> bool | None:
        """Compare the anomaly score with a configured threshold."""
        limit = _finite_number(threshold)

        if limit is None or limit <= 0:
            raise ValueError("MAD threshold must be positive and finite")

        score = self.score(value)

        if score is None:
            return None

        return score >= limit


def fit_mad(
    healthy_values: Iterable[float | None],
    *,
    min_samples: int = 5,
) -> MADBaseline:
    """Fit a robust baseline using healthy training data only."""
    if (
        not isinstance(min_samples, int)
        or isinstance(min_samples, bool)
        or min_samples < 2
    ):
        raise ValueError("min_samples must be an integer >= 2")

    values = []

    for value in healthy_values:
        number = _finite_number(value)

        if number is None:
            raise ValueError("Training values must be finite numbers")

        values.append(number)

    if len(values) < min_samples:
        raise ValueError("Insufficient healthy training observations")

    center = median(values)
    mad = median(abs(value - center) for value in values)

    if not isfinite(center) or not isfinite(mad):
        raise ValueError("Invalid fitted statistics")

    return MADBaseline(
        center=center,
        mad=mad,
        n_samples=len(values),
    )
