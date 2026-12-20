"""Live Prometheus smoke test."""

import argparse
from datetime import datetime, timezone

from data.etl.prometheus_client import (
    PrometheusClient,
    last_closed_window,
)


HOST_TARGETS = ("s1.host", "s2.host", "s3.host")
APP_TARGETS = ("s3.lab-api",)
ALL_TARGETS = HOST_TARGETS + APP_TARGETS

METRICS = {
    "cpu_pct": ALL_TARGETS,
    "ram_pct": ALL_TARGETS,
    "disk_pct": HOST_TARGETS,
    "net_rx_Bps": HOST_TARGETS,
    "net_tx_Bps": HOST_TARGETS,
    "net_err_ps": HOST_TARGETS,
    "uptime_s": HOST_TARGETS,
    "latency_ms": APP_TARGETS,
    "err_pct": APP_TARGETS,
    "availability": APP_TARGETS,
}


def main():

    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    args = parser.parse_args()

    client = PrometheusClient(args.url)

    end = last_closed_window()
    start = end - 240

    print("Prometheus live smoke test")
    print(
        "Latest closed window:",
        datetime.fromtimestamp(
            end, timezone.utc
        ).isoformat(),
    )

    for metric, targets in METRICS.items():

        aggregation = (
            "min_over_time"
            if metric == "availability"
            else "avg_over_time"
        )

        values = client.query_range(
            f"{aggregation}(aiops:{metric}[1m])",
            start,
            end,
        )

        counts = client.query_range(
            f"count_over_time(aiops:{metric}[1m])",
            start,
            end,
        )

        print(f"\nMetric: {metric}")

        for target_id in targets:

            value = values.get(target_id, {}).get(end)
            count = counts.get(target_id, {}).get(end)

            print(
                f"  {target_id:15} | "
                f"value={value} | count={count}"
            )

    print("\nAll Prometheus queries completed.")


if __name__ == "__main__":
    main()
