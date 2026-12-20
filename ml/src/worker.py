import logging
from dataclasses import dataclass
from datetime import datetime

from ml.src.engine import InferenceEngine
from ml.src.input_validation import (
    ALL_METRICS,
    PROFILE_METRICS,
    TARGET_PROFILES,
    validate_feature_window,
)
from ml.src.repository import PostgresRepository

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class CycleStats:
    window_end: datetime
    targets: int
    missing_windows: int
    invalid_windows: int
    invalid_history: int
    unsupported_targets: int
    generated_results: int
    unknown_results: int
    written_results: int


def _missing_row(
    target_id: str,
    window_end: datetime,
) -> dict:
    """Build an internal unknown-data placeholder."""
    profile = TARGET_PROFILES[target_id]

    row = dict.fromkeys(ALL_METRICS)

    row.update(
        {
            "target_id": target_id,
            "window_end": window_end,
            "ingested_at": window_end,
            "schema_version": 1,
            "quality": "missing",
            "counts": dict.fromkeys(
                PROFILE_METRICS[profile],
                0,
            ),
        }
    )

    return row


def run_window(
    repository: PostgresRepository,
    engine: InferenceEngine,
    window_end: datetime,
) -> CycleStats:
    """Process one minute atomically."""
    missing = 0
    invalid = 0
    invalid_history = 0
    unsupported = 0
    results = []

    with repository.connection.transaction():
        targets = repository.fetch_enabled_targets()

        rows = {row["target_id"]: row for row in repository.fetch_windows(window_end)}

        for target_id in targets:
            if target_id not in TARGET_PROFILES:
                unsupported += 1
                LOGGER.warning(
                    "Unsupported target: %s",
                    target_id,
                )
                continue

            row = rows.get(target_id)

            if row is None:
                missing += 1
                row = _missing_row(target_id, window_end)

            try:
                window = validate_feature_window(row)
            except (TypeError, ValueError):
                invalid += 1
                LOGGER.warning(
                    "Invalid feature window for %s at %s",
                    target_id,
                    window_end,
                )

                row = _missing_row(target_id, window_end)
                window = validate_feature_window(row)

            history = []

            if window.profile == "host" and window.quality == "valid":
                previous = repository.fetch_history(
                    target_id,
                    window_end,
                    previous_samples=(engine.forecast_config.history_samples - 1),
                )

                for item in previous:
                    try:
                        validate_feature_window(item)
                    except (TypeError, ValueError):
                        invalid_history += 1
                        LOGGER.warning(
                            "Invalid historical window for %s",
                            target_id,
                        )
                    else:
                        history.append(item)

            results.extend(engine.infer(row, history))

        written = repository.upsert_results(results)

    return CycleStats(
        window_end=window_end,
        targets=len(targets),
        missing_windows=missing,
        invalid_windows=invalid,
        invalid_history=invalid_history,
        unsupported_targets=unsupported,
        generated_results=len(results),
        unknown_results=sum(result["quality"] != "valid" for result in results),
        written_results=written,
    )
