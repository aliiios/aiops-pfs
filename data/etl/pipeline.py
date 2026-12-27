
"""Orchestration of the AIOps feature ingestion pipeline."""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from data.etl.catalog import Catalog
from data.etl.extraction import extract_feature_batch
from data.etl.prometheus_client import (
    PrometheusClient,
    last_closed_window,
)
from data.etl.repository import FeatureRepository


DEFAULT_SOURCE = "prometheus"
DEFAULT_BOOTSTRAP_WINDOWS = 5
DEFAULT_MAX_BATCH_WINDOWS = 60


@dataclass(frozen=True)
class BatchResult:
    """Summary of a single ETL execution."""

    checkpoint_before: int | None
    checkpoint_after: int | None

    start: int | None
    end: int | None
    latest_closed: int

    extracted_rows: int
    affected_rows: int

    quality_counts: dict[str, int]

    remaining_windows: int
    inserted_rows: int = 0


def run_once(
    client: PrometheusClient,
    catalog: Catalog,
    repository: FeatureRepository,
    *,
    source: str = DEFAULT_SOURCE,
    bootstrap_windows: int = DEFAULT_BOOTSTRAP_WINDOWS,
    max_batch_windows: int = DEFAULT_MAX_BATCH_WINDOWS,
    now: datetime | None = None,
) -> BatchResult:
    """Extract and persist one contiguous batch of windows."""

    if not source:
        raise ValueError("Source must not be empty")

    if not 1 <= bootstrap_windows <= 60:
        raise ValueError(
            "bootstrap_windows must be between 1 and 60"
        )

    if not 1 <= max_batch_windows <= 60:
        raise ValueError(
            "max_batch_windows must be between 1 and 60"
        )

    step = catalog.aggregation.step_s

    if step != 60:
        raise ValueError("Unsupported window step")

    latest = last_closed_window(now)

    previous = repository.get_checkpoint(source)

    if previous is not None and previous % step:
        raise ValueError("Unaligned checkpoint")

    # Bootstrap or resume from the committed checkpoint.
    if previous is None:
        start = latest - (bootstrap_windows - 1) * step
    else:
        start = previous + step

    # Nothing new to process.
    if start > latest:
        return BatchResult(
            checkpoint_before=previous,
            checkpoint_after=previous,
            start=None,
            end=None,
            latest_closed=latest,
            extracted_rows=0,
            affected_rows=0,
            quality_counts={},
            remaining_windows=0,
        )

    # Bound the amount of work per batch.
    end = min(
        latest,
        start + (max_batch_windows - 1) * step,
    )

    # Obtain expected targets independently of extraction.
    if isinstance(catalog.targets, Mapping):
        target_ids = set(catalog.targets)
    else:
        target_ids = {
            target.target_id
            for target in catalog.targets
        }

    # Extract and normalize the entire batch.
    rows = extract_feature_batch(
        client,
        catalog,
        start,
        end,
    )

    quality_counts = dict(
        Counter(row["quality"] for row in rows)
    )

    # Persist features and checkpoint atomically.
    write_stats = repository.save_batch_with_stats(
        rows,
        source=source,
        expected_previous=previous,
        start=start,
        end=end,
        target_ids=target_ids,
    )

    return BatchResult(
        checkpoint_before=previous,
        checkpoint_after=end,
        start=start,
        end=end,
        latest_closed=latest,
        extracted_rows=len(rows),
        affected_rows=write_stats.affected_rows,
        inserted_rows=write_stats.inserted_rows,
        quality_counts=quality_counts,
        remaining_windows=(latest - end) // step,
    )
