from pathlib import Path

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from ml.eval.evaluate_forecast import (
    evaluate_run,
    observed_value,
)
from ml.eval.forecast_fixture import build_forecast_runs
from ml.src.forecasting import load_forecast_config


def main():
    config = load_forecast_config("ml/configs/forecast.json")

    runs = [run for run in build_forecast_runs(seed=42) if run.partition == "test"]

    figure = Figure(
        figsize=(11, 15),
        layout="constrained",
    )

    FigureCanvasAgg(figure)

    axes = figure.subplots(
        nrows=len(runs),
        ncols=1,
        squeeze=False,
    )

    for axis, run in zip(axes[:, 0], runs, strict=True):
        origin = run.observations[0].timestamp

        actual_times = [
            (observation.timestamp - origin).total_seconds() / 60
            for observation in run.observations
        ]

        actual_values = [
            observed_value(observation) for observation in run.observations
        ]

        axis.plot(
            actual_times,
            actual_values,
            color="#202020",
            linewidth=2,
            label="Actual",
        )

        rows = evaluate_run(run, config)

        for method, color in (
            ("persistence", "#2563eb"),
            ("linear", "#16a34a"),
        ):
            selected = [row for row in rows if row.prediction.method == method]

            times = [(row.future_ts - origin).total_seconds() / 60 for row in selected]

            values = [row.prediction.value for row in selected]

            axis.plot(
                times,
                values,
                linestyle="--",
                color=color,
                linewidth=1.6,
                label=method.capitalize(),
            )

        axis.axhline(
            config.threshold_pct,
            color="#dc2626",
            linestyle=":",
            label="Threshold",
        )

        axis.set_title(run.scenario.replace("_", " ").title())

        axis.set_ylabel("Disk utilization (%)")
        axis.set_xlabel("Minutes since run start")
        axis.set_ylim(0, 100)
        axis.grid(alpha=0.25)
        axis.legend(loc="lower right", ncols=2)

    figure.suptitle(
        "Synthetic disk forecasting — 300-second horizon",
        fontsize=16,
        fontweight="bold",
    )

    output = Path("docs/m3/figures/forecast_synthetic_test.png")

    output.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    figure.savefig(output, dpi=150)

    print("Figure generated:", output)


if __name__ == "__main__":
    main()
