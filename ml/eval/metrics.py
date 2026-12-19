from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class BinaryMetrics:
    tp: int
    tn: int
    fp: int
    fn: int
    unknown: int

    @property
    def evaluated(self) -> int:
        return self.tp + self.tn + self.fp + self.fn

    @property
    def coverage(self) -> float:
        total = self.evaluated + self.unknown
        return self.evaluated / total if total else 0.0

    @property
    def precision(self) -> float:
        denominator = self.tp + self.fp
        return self.tp / denominator if denominator else 0.0

    @property
    def recall(self) -> float:
        denominator = self.tp + self.fn
        return self.tp / denominator if denominator else 0.0

    @property
    def f1(self) -> float | None:
        if self.evaluated == 0:
            return None

        denominator = 2 * self.tp + self.fp + self.fn
        return 2 * self.tp / denominator if denominator else 0.0


def evaluate_binary(
    labels: Sequence[int],
    predictions: Sequence[bool | None],
) -> BinaryMetrics:
    """Evaluate binary predictions while tracking unknown results."""
    if len(labels) != len(predictions):
        raise ValueError("Labels and predictions must have equal lengths")

    tp = tn = fp = fn = unknown = 0

    for label, prediction in zip(labels, predictions, strict=True):
        if label not in (0, 1):
            raise ValueError("Labels must be 0 or 1")

        if prediction is None:
            unknown += 1
            continue

        if prediction is True:
            if label == 1:
                tp += 1
            else:
                fp += 1
        elif prediction is False:
            if label == 0:
                tn += 1
            else:
                fn += 1
        else:
            raise ValueError("Invalid prediction")

    return BinaryMetrics(
        tp=tp,
        tn=tn,
        fp=fp,
        fn=fn,
        unknown=unknown,
    )
