import pandas as pd

from ml.eval.calibrate_isolation_forest import (
    predict_from_scores,
    select_if_threshold,
)
from ml.eval.calibration import select_mad_threshold
from ml.eval.compare_baselines import (
    MAD_CANDIDATES,
    common_scores,
)
from ml.eval.metrics import evaluate_binary
from ml.eval.synthetic_fixture import build_synthetic_fixture
from ml.src.config import load_baseline_config
from ml.src.robust_baseline import fit_mad
from ml.train.train_isolation_forest import (
    fit_fixture_model,
    select_healthy_training,
)


def joint_labels(frame):
    """One anomaly if CPU or disk is labelled abnormal."""
    if not frame[["cpu_label", "disk_label"]].isin([0, 1]).all().all():
        raise ValueError("Invalid binary labels")

    return ((frame["cpu_label"] == 1) | (frame["disk_label"] == 1)).astype(int).tolist()


def joint_scores(frame, model, cpu_mad, disk_mad, config):
    """Produce scores using identical eligible windows."""
    cpu_static, cpu_robust = common_scores(
        frame,
        "cpu_pct",
        cpu_mad,
        config.cpu_threshold_pct,
    )

    disk_static, disk_robust = common_scores(
        frame,
        "disk_pct",
        disk_mad,
        config.disk_threshold_pct,
    )

    forest = model.score_windows(
        frame.loc[:, list(model.feature_names)],
        quality_ok=frame["quality_ok"].tolist(),
    )

    scores = {
        "static": [],
        "mad": [],
        "isolation_forest": [],
    }

    for cs, ds, cm, dm, anomaly in zip(
        cpu_static,
        disk_static,
        cpu_robust,
        disk_robust,
        forest,
        strict=True,
    ):
        if any(value is None for value in (cs, ds, cm, dm, anomaly)):
            for values in scores.values():
                values.append(None)

            continue

        scores["static"].append(max(cs, ds))
        scores["mad"].append(max(cm, dm))
        scores["isolation_forest"].append(anomaly)

    return scores


def run_joint_comparison(data, config):
    """Train, calibrate, freeze, then evaluate."""
    train = data[data["partition"] == "train"]
    validation = data[data["partition"] == "validation"]
    test = data[data["partition"] == "test"]

    if any(frame.empty for frame in (train, validation, test)):
        raise ValueError("Missing data partition")

    if not (
        train["window_end"].max() < validation["window_end"].min()
        and validation["window_end"].max() < test["window_end"].min()
    ):
        raise ValueError("Invalid chronological separation")

    healthy = select_healthy_training(data)

    cpu_mad = fit_mad(
        healthy["cpu_pct"].tolist(),
        min_samples=config.mad_min_train_samples,
    )

    disk_mad = fit_mad(
        healthy["disk_pct"].tolist(),
        min_samples=config.mad_min_train_samples,
    )

    model = fit_fixture_model(
        data,
        seed=config.random_seed,
    )

    # Calibration: validation data only.
    validation_labels = joint_labels(validation)

    validation_scores = joint_scores(
        validation,
        model,
        cpu_mad,
        disk_mad,
        config,
    )

    mad_calibration = select_mad_threshold(
        validation_labels,
        validation_scores["mad"],
        MAD_CANDIDATES,
    )

    if_calibration = select_if_threshold(
        validation_labels,
        validation_scores["isolation_forest"],
    )

    thresholds = {
        "static": 0.0,
        "mad": mad_calibration.threshold,
        "isolation_forest": if_calibration.threshold,
    }

    # Thresholds are fixed.
    # No training or calibration below this point.
    test_scores = joint_scores(
        test,
        model,
        cpu_mad,
        disk_mad,
        config,
    )

    rows = []

    for partition, frame, scores in (
        ("validation", validation, validation_scores),
        ("test", test, test_scores),
    ):
        labels = joint_labels(frame)

        for method, threshold in thresholds.items():
            predictions = predict_from_scores(
                scores[method],
                threshold,
            )

            metrics = evaluate_binary(
                labels,
                predictions,
            )

            rows.append(
                {
                    "partition": partition,
                    "method": method,
                    "threshold": threshold,
                    "tp": metrics.tp,
                    "tn": metrics.tn,
                    "fp": metrics.fp,
                    "fn": metrics.fn,
                    "unknown": metrics.unknown,
                    "precision": metrics.precision,
                    "recall": metrics.recall,
                    "f1": metrics.f1,
                    "coverage": metrics.coverage,
                }
            )

    return pd.DataFrame(rows)


def main():
    config = load_baseline_config("ml/configs/baselines.json")

    data = build_synthetic_fixture(seed=config.random_seed)

    results = run_joint_comparison(data, config)

    print("SYNTHETIC MULTIVARIATE MODEL COMPARISON")
    print("Random seed:", config.random_seed)
    print(results.to_string(index=False))


if __name__ == "__main__":
    main()
