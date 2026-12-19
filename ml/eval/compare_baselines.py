import pandas as pd

from ml.eval.calibration import select_mad_threshold
from ml.eval.metrics import evaluate_binary
from ml.eval.synthetic_fixture import build_synthetic_fixture
from ml.src.baselines import threshold_score
from ml.src.config import load_baseline_config
from ml.src.robust_baseline import fit_mad

MAD_CANDIDATES = (
    1.5,
    2.0,
    2.5,
    3.0,
    3.5,
    4.0,
    5.0,
    6.0,
    8.0,
    10.0,
)


def common_scores(frame, feature, model, static_threshold):
    """Score identical eligible windows for both methods."""
    static_scores = []
    mad_scores = []

    for value, quality in zip(
        frame[feature],
        frame["quality_ok"],
        strict=True,
    ):
        static = None
        mad = None

        if quality:
            static = threshold_score(value, threshold=static_threshold)
            mad = model.score(value)

        if static is None or mad is None:
            static = mad = None

        static_scores.append(static)
        mad_scores.append(mad)

    return static_scores, mad_scores


def run_comparison(data, config):
    """Fit, calibrate and evaluate both baselines."""
    train = data[data["partition"] == "train"]
    validation = data[data["partition"] == "validation"]
    test = data[data["partition"] == "test"]

    if not (
        train["window_end"].max() < validation["window_end"].min()
        and validation["window_end"].max() < test["window_end"].min()
    ):
        raise ValueError("Invalid chronological separation")

    healthy = train[
        train["quality_ok"] & (train["cpu_label"] == 0) & (train["disk_label"] == 0)
    ]

    specifications = {
        "cpu": config.cpu_threshold_pct,
        "disk": config.disk_threshold_pct,
    }

    frozen_models = {}

    # Training and validation only.
    for metric, static_threshold in specifications.items():
        feature = f"{metric}_pct"
        label = f"{metric}_label"

        model = fit_mad(
            healthy[feature].tolist(),
            min_samples=config.mad_min_train_samples,
        )

        _, mad_scores = common_scores(validation, feature, model, static_threshold)

        calibration = select_mad_threshold(
            validation[label].tolist(),
            mad_scores,
            MAD_CANDIDATES,
        )

        frozen_models[metric] = (
            model,
            static_threshold,
            calibration.threshold,
        )

    # No fitting or calibration below this point.
    rows = []

    for partition, frame in (
        ("validation", validation),
        ("test", test),
    ):
        for metric, parameters in frozen_models.items():
            model, static_threshold, mad_threshold = parameters

            feature = f"{metric}_pct"
            labels = frame[f"{metric}_label"].tolist()

            static_scores, mad_scores = common_scores(
                frame, feature, model, static_threshold
            )

            methods = (
                (
                    "static",
                    static_threshold,
                    [
                        None if score is None else bool(score >= 0)
                        for score in static_scores
                    ],
                ),
                (
                    "mad",
                    mad_threshold,
                    [
                        None if score is None else bool(score >= mad_threshold)
                        for score in mad_scores
                    ],
                ),
            )

            for method, threshold, predictions in methods:
                result = evaluate_binary(labels, predictions)

                rows.append(
                    {
                        "partition": partition,
                        "feature": feature,
                        "method": method,
                        "threshold": threshold,
                        "tp": result.tp,
                        "tn": result.tn,
                        "fp": result.fp,
                        "fn": result.fn,
                        "unknown": result.unknown,
                        "precision": result.precision,
                        "recall": result.recall,
                        "f1": result.f1,
                        "coverage": result.coverage,
                    }
                )

    return pd.DataFrame(rows)


if __name__ == "__main__":
    config = load_baseline_config("ml/configs/baselines.json")
    data = build_synthetic_fixture(config.random_seed)

    report = run_comparison(data, config)

    print("SYNTHETIC BASELINE COMPARISON")
    print("Configuration:", config.version)
    print("Seed:", config.random_seed)
    print("MAD candidates:", MAD_CANDIDATES)
    print(report.to_string(index=False, float_format="%.3f"))
