from collections import defaultdict
from dataclasses import asdict
from datetime import timedelta

import pandas as pd

from ml.eval.evaluate_forecast import evaluate_run, summarize_forecasts
from ml.eval.evaluate_lead_time import evaluate_early_warnings
from ml.eval.forecast_fixture import DiskRun
from ml.eval.metrics import evaluate_binary
from ml.src.baselines import threshold_alert
from ml.src.feature_extraction import extract_feature_vector
from ml.src.forecasting import DiskObservation

METHODS = ("static", "mad", "isolation_forest")


def anomaly_predictions(examples, fitted, calibrated, config):
    """Apply frozen models without fitting or adjusting thresholds."""
    predictions = {method: [None] * len(examples) for method in METHODS}

    mad_models = defaultdict(dict)
    profiles = defaultdict(list)

    for (target, metric), baseline in fitted.mad_baselines.items():
        mad_models[target][metric] = baseline

    for index, example in enumerate(examples):
        window = example.window

        if window.quality != "valid":
            continue

        limits = {"cpu_pct": config.cpu_threshold_pct}

        if window.profile == "host":
            limits["disk_pct"] = config.disk_threshold_pct

        static = [
            threshold_alert(window.metrics[metric], threshold=limit)
            for metric, limit in limits.items()
        ]

        if all(value is not None for value in static):
            predictions["static"][index] = any(static)

        models = mad_models.get(window.target_id, {})
        calibration = calibrated.mad_thresholds.get(window.target_id)

        if models and calibration is not None:
            scores = [
                model.score(window.metrics[metric]) for metric, model in models.items()
            ]

            if all(score is not None for score in scores):
                predictions["mad"][index] = max(scores) >= calibration.threshold

        vector = extract_feature_vector(window)

        if vector is not None:
            profiles[window.profile].append((index, vector.values))

    for profile, items in profiles.items():
        model = fitted.if_models.get(profile)
        calibration = calibrated.if_thresholds.get(profile)

        if model is None or calibration is None:
            continue

        frame = pd.DataFrame(
            [values for _, values in items],
            columns=list(model.feature_names),
        )

        scores = model.score_windows(
            frame,
            quality_ok=[True] * len(frame),
        )

        for (index, _), score in zip(items, scores, strict=True):
            if score is not None:
                predictions["isolation_forest"][index] = score >= calibration.threshold

    return predictions


def summarize_anomalies(labels, predictions):
    metrics = evaluate_binary(labels, predictions)

    observed_normal = metrics.tn + metrics.fp

    return {
        **asdict(metrics),
        "precision": metrics.precision,
        "recall": metrics.recall,
        "f1": metrics.f1,
        "coverage": metrics.coverage,
        "false_positives_per_observed_normal_hour": (
            60 * metrics.fp / observed_normal if observed_normal else None
        ),
    }


def evaluate_cloudlab_anomalies(
    examples,
    fitted,
    calibrated,
    config,
):
    """Compare methods on individual and common eligible windows."""
    labels = [int(example.label == "anomaly") for example in examples]

    predictions = anomaly_predictions(
        examples,
        fitted,
        calibrated,
        config,
    )

    common = [
        index
        for index in range(len(examples))
        if all(predictions[method][index] is not None for method in METHODS)
    ]

    return {
        "method_specific": {
            method: summarize_anomalies(
                labels,
                predictions[method],
            )
            for method in METHODS
        },
        "common_support_windows": len(common),
        "common_support": {
            method: summarize_anomalies(
                [labels[index] for index in common],
                [predictions[method][index] for index in common],
            )
            for method in METHODS
        },
    }


def phase_segments(examples):
    """Preserve target, run, phase and time discontinuities."""
    ordered = sorted(
        examples,
        key=lambda item: (
            item.window.target_id,
            item.run_id,
            item.window.window_end,
        ),
    )

    segments = []

    for item in ordered:
        if not segments:
            segments.append([item])
            continue

        previous = segments[-1][-1]

        consecutive = (
            previous.window.target_id == item.window.target_id
            and previous.run_id == item.run_id
            and previous.phase == item.phase
            and previous.label == item.label
            and item.window.window_end - previous.window.window_end
            == timedelta(minutes=1)
        )

        if consecutive:
            segments[-1].append(item)
        else:
            segments.append([item])

    return segments


def detection_delays(examples, predictions):
    """Measure delays from first eligible labelled fault window."""
    if len(examples) != len(predictions):
        raise ValueError("Prediction length mismatch")

    decisions = {
        (item.window.target_id, item.run_id, item.window.window_end): value
        for item, value in zip(examples, predictions, strict=True)
    }

    detected = 0
    missed = 0
    unassessable = 0
    delays = []

    for segment in phase_segments(examples):
        if segment[0].label != "anomaly":
            continue

        outcomes = [
            decisions[
                item.window.target_id,
                item.run_id,
                item.window.window_end,
            ]
            for item in segment
        ]

        if all(value is None for value in outcomes):
            unassessable += 1
            continue

        if True not in outcomes:
            missed += 1
            continue

        detected += 1
        first = outcomes.index(True)

        delay = (
            segment[first].window.window_end - segment[0].window.window_end
        ).total_seconds()

        delays.append(delay)

    return {
        "detected_episodes": detected,
        "missed_episodes": missed,
        "unassessable_episodes": unassessable,
        "delays_s": delays,
    }


def evaluate_cloudlab_forecasts(
    examples,
    config,
    *,
    partition,
):
    """Evaluate forecasts without bridging excluded windows."""
    rows = []
    warning_reports = defaultdict(list)

    host_examples = [item for item in examples if item.window.profile == "host"]

    for segment in phase_segments(host_examples):
        first = segment[0]

        run = DiskRun(
            run_id=first.run_id,
            partition=partition,
            scenario=first.phase or "unphased",
            observations=tuple(
                DiskObservation(
                    timestamp=item.window.window_end,
                    value=item.window.metrics["disk_pct"],
                    quality_ok=item.window.quality == "valid",
                )
                for item in segment
            ),
        )

        rows.extend(evaluate_run(run, config))

        for method in ("persistence", "linear"):
            warning_reports[method].append(
                asdict(
                    evaluate_early_warnings(
                        run,
                        config,
                        method=method,
                    )
                )
            )

    return {
        method: {
            "forecast_metrics": asdict(
                summarize_forecasts(
                    [row for row in rows if row.prediction.method == method]
                )
            ),
            "early_warning_segments": warning_reports[method],
        }
        for method in ("persistence", "linear")
    }
