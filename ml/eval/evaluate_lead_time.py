from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import pairwise
from statistics import mean

from ml.eval.evaluate_forecast import (
    evaluate_run,
    observed_value,
)
from ml.eval.forecast_fixture import (
    DiskRun,
    build_forecast_runs,
)
from ml.src.forecasting import (
    ForecastConfig,
    load_forecast_config,
)


@dataclass(frozen=True)
class EarlyWarningMetrics:
    observed_crossings: int
    assessable_crossings: int
    detected_crossings: int
    missed_crossings: int
    unassessable_crossings: int
    warning_windows: int
    matched_warning_windows: int
    false_warning_windows: int
    unknown_warning_windows: int
    lead_times_s: tuple[float, ...]

    @property
    def mean_lead_time_s(self) -> float | None:
        if not self.lead_times_s:
            return None

        return mean(self.lead_times_s)


def evaluate_early_warnings(
    run: DiskRun,
    config: ForecastConfig,
    *,
    method: str,
) -> EarlyWarningMetrics:
    """Evaluate warnings before observed threshold crossings."""
    if method not in ("persistence", "linear"):
        raise ValueError("Unknown forecasting method")

    interval = timedelta(seconds=config.sampling_interval_s)

    actuals = {
        observation.timestamp: observed_value(observation)
        for observation in run.observations
    }

    crossings = set()

    for previous, current in pairwise(run.observations):
        before = actuals[previous.timestamp]
        after = actuals[current.timestamp]

        if (
            current.timestamp - previous.timestamp == interval
            and before is not None
            and after is not None
            and before < config.threshold_pct <= after
        ):
            crossings.add(current.timestamp)

    opportunities = set()
    earliest_warnings: dict[datetime, datetime] = {}

    warnings = 0
    matched = 0
    false_warnings = 0
    unknown_warnings = 0

    for row in evaluate_run(run, config):
        prediction = row.prediction

        if prediction.method != method:
            continue

        if (
            row.current_value is None
            or row.current_value >= config.threshold_pct
            or prediction.quality != "valid"
            or prediction.breach_predicted is None
        ):
            continue

        warning = prediction.breach_predicted

        if warning:
            warnings += 1

        timestamp = row.window_end + interval
        crossing = None
        future_known = True

        while timestamp <= row.future_ts:
            value = actuals.get(timestamp)

            if value is None:
                future_known = False
                break

            if value >= config.threshold_pct:
                crossing = timestamp
                break

            timestamp += interval

        if not future_known:
            if warning:
                unknown_warnings += 1
            continue

        if crossing is not None:
            opportunities.add(crossing)

            if warning:
                matched += 1

                previous_warning = earliest_warnings.get(crossing)

                if previous_warning is None or row.window_end < previous_warning:
                    earliest_warnings[crossing] = row.window_end

        elif warning:
            false_warnings += 1

    lead_times = tuple(
        (crossing - earliest_warnings[crossing]).total_seconds()
        for crossing in sorted(earliest_warnings)
    )

    detected = len(earliest_warnings)

    return EarlyWarningMetrics(
        observed_crossings=len(crossings),
        assessable_crossings=len(opportunities),
        detected_crossings=detected,
        missed_crossings=len(opportunities) - detected,
        unassessable_crossings=(len(crossings) - len(opportunities)),
        warning_windows=warnings,
        matched_warning_windows=matched,
        false_warning_windows=false_warnings,
        unknown_warning_windows=unknown_warnings,
        lead_times_s=lead_times,
    )


def main():
    config = load_forecast_config("ml/configs/forecast.json")

    runs = build_forecast_runs(seed=42)

    print("SYNTHETIC EARLY-WARNING EVALUATION")

    for partition in ("validation", "test"):
        for method in ("persistence", "linear"):
            results = [
                evaluate_early_warnings(
                    run,
                    config,
                    method=method,
                )
                for run in runs
                if run.partition == partition
            ]

            lead_times = [lead for result in results for lead in result.lead_times_s]

            print(f"\n{partition.upper()} - {method}")

            for field in (
                "observed_crossings",
                "assessable_crossings",
                "detected_crossings",
                "missed_crossings",
                "unassessable_crossings",
                "warning_windows",
                "matched_warning_windows",
                "false_warning_windows",
                "unknown_warning_windows",
            ):
                total = sum(getattr(result, field) for result in results)
                print(f"{field}: {total}")

            print("Lead times (s):", lead_times)

            print(
                "Mean lead time (s):",
                mean(lead_times) if lead_times else None,
            )


if __name__ == "__main__":
    main()
