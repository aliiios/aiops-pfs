"""Extract and normalize Prometheus feature batches."""

from datetime import datetime, timezone

from data.etl.catalog import Catalog

from data.etl.normalization import (
    build_feature_window,
)

from data.etl.prometheus_client import (
    PrometheusClient,
    PrometheusError,
)


def extract_feature_batch(
    client: PrometheusClient,
    catalog: Catalog,
    start: int,
    end: int,
) -> list[dict]:
    """Build features for all targets and window ends."""

    step = catalog.aggregation.step_s
    window = catalog.aggregation.window_s

    if type(start) is not int or type(end) is not int:
        raise ValueError("Timestamps must be integers")

    if start > end:
        raise ValueError("Invalid batch interval")

    if start % step or end % step:
        raise ValueError("Batch must be minute-aligned")

    if end - start + window > 3600:
        raise ValueError("Batch exceeds one hour")

    raw_data = {}

    # Retrieve each standardized metric once per batch.
    for name, metric in catalog.metrics.items():

        series = client.query_raw_range(
            metric_name=metric.prometheus_name,
            start=start - window,
            end=end,
        )

        unknown_targets = (
            set(series) - set(catalog.targets)
        )

        if unknown_targets:
            raise PrometheusError(
                f"Unknown Prometheus targets: "
                f"{sorted(unknown_targets)}"
            )

        raw_data[name] = series

    rows = []

    ingested_at = datetime.now(timezone.utc)

    for window_end in range(
        start,
        end + step,
        step,
    ):

        for target_id in catalog.targets:

            samples_by_metric = {
                metric_name: raw_data[metric_name].get(
                    target_id, {}
                )
                for metric_name in (
                    catalog.required_metrics_for(target_id)
                )
            }

            row = build_feature_window(
                catalog=catalog,
                target_id=target_id,
                window_end=window_end,
                samples_by_metric=samples_by_metric,
                ingested_at=ingested_at,
            )

            rows.append(row)

    return rows
