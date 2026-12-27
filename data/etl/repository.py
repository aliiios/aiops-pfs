
"""PostgreSQL repository for AIOps feature windows."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone

import psycopg

from psycopg.types.json import Jsonb


UPSERT_FEATURES = """
INSERT INTO public.features (
    target_id,
    window_end,
    cpu_pct,
    ram_pct,
    disk_pct,
    "net_rx_Bps",
    "net_tx_Bps",
    net_err_ps,
    uptime_s,
    latency_ms,
    err_pct,
    availability,
    counts,
    quality,
    schema_version,
    ingested_at
)
VALUES (
    %(target_id)s,
    %(window_end)s,
    %(cpu_pct)s,
    %(ram_pct)s,
    %(disk_pct)s,
    %(net_rx_Bps)s,
    %(net_tx_Bps)s,
    %(net_err_ps)s,
    %(uptime_s)s,
    %(latency_ms)s,
    %(err_pct)s,
    %(availability)s,
    %(counts)s,
    %(quality)s,
    %(schema_version)s,
    %(ingested_at)s
)
ON CONFLICT (target_id, window_end)
DO UPDATE SET
    cpu_pct = EXCLUDED.cpu_pct,
    ram_pct = EXCLUDED.ram_pct,
    disk_pct = EXCLUDED.disk_pct,
    "net_rx_Bps" = EXCLUDED."net_rx_Bps",
    "net_tx_Bps" = EXCLUDED."net_tx_Bps",
    net_err_ps = EXCLUDED.net_err_ps,
    uptime_s = EXCLUDED.uptime_s,
    latency_ms = EXCLUDED.latency_ms,
    err_pct = EXCLUDED.err_pct,
    availability = EXCLUDED.availability,
    counts = EXCLUDED.counts,
    quality = EXCLUDED.quality,
    schema_version = EXCLUDED.schema_version,
    ingested_at = EXCLUDED.ingested_at

WHERE
    CASE EXCLUDED.quality
        WHEN 'valid' THEN 2
        WHEN 'partial' THEN 1
        WHEN 'missing' THEN 0
    END
    >=
    CASE features.quality
        WHEN 'valid' THEN 2
        WHEN 'partial' THEN 1
        WHEN 'missing' THEN 0
    END

AND ROW(
    features.cpu_pct,
    features.ram_pct,
    features.disk_pct,
    features."net_rx_Bps",
    features."net_tx_Bps",
    features.net_err_ps,
    features.uptime_s,
    features.latency_ms,
    features.err_pct,
    features.availability,
    features.counts,
    features.quality,
    features.schema_version
)
IS DISTINCT FROM ROW(
    EXCLUDED.cpu_pct,
    EXCLUDED.ram_pct,
    EXCLUDED.disk_pct,
    EXCLUDED."net_rx_Bps",
    EXCLUDED."net_tx_Bps",
    EXCLUDED.net_err_ps,
    EXCLUDED.uptime_s,
    EXCLUDED.latency_ms,
    EXCLUDED.err_pct,
    EXCLUDED.availability,
    EXCLUDED.counts,
    EXCLUDED.quality,
    EXCLUDED.schema_version
);
"""


@dataclass(frozen=True)
class BatchWriteStats:
    """Counts measured inside the same transaction as feature upserts."""

    inserted_rows: int
    affected_rows: int


class FeatureRepository:
    """Persist normalized feature windows."""

    def __init__(
        self,
        connection: psycopg.Connection,
    ):
        self.connection = connection

    def upsert_features(
        self,
        rows: Iterable[dict],
    ) -> int:
        """Insert or update a batch transactionally."""

        parameters = []
        seen = set()

        for row in rows:

            key = (
                row["target_id"],
                row["window_end"],
            )

            if key in seen:
                raise ValueError(
                    f"Duplicate feature key: {key}"
                )

            seen.add(key)

            params = dict(row)

            params["counts"] = Jsonb(
                row["counts"]
            )

            parameters.append(params)

        if not parameters:
            return 0

        with self.connection.transaction():

            with self.connection.cursor() as cursor:

                cursor.executemany(
                    UPSERT_FEATURES,
                    parameters,
                )

                affected = cursor.rowcount

        return affected

    def get_checkpoint(self, source: str) -> int | None:
        """Return the last committed window as a Unix timestamp."""

        with self.connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT committed_until
                FROM public.cursors
                WHERE source = %s
                """,
                (source,),
            )

            row = cursor.fetchone()

        if row is None:
            return None

        return int(row[0].timestamp())

    def save_batch(
        self,
        rows,
        *,
        source: str,
        expected_previous: int | None,
        start: int,
        end: int,
        target_ids,
    ) -> int:
        """Persist features and checkpoint atomically; return changed rows."""
        return self.save_batch_with_stats(
            rows,
            source=source,
            expected_previous=expected_previous,
            start=start,
            end=end,
            target_ids=target_ids,
        ).affected_rows

    def save_batch_with_stats(
        self,
        rows,
        *,
        source: str,
        expected_previous: int | None,
        start: int,
        end: int,
        target_ids,
    ) -> BatchWriteStats:
        """Persist atomically and report inserted and changed feature rows."""

        if not self.connection.autocommit:
            raise ValueError("Autocommit connection required")

        if not source:
            raise ValueError("Source must not be empty")

        if start % 60 or end % 60 or start > end:
            raise ValueError("Invalid window range")

        if (end - start) // 60 + 1 > 60:
            raise ValueError("Batch exceeds 60 windows")

        if (
            expected_previous is not None
            and start != expected_previous + 60
        ):
            raise ValueError("Non-contiguous batch")

        rows = list(rows)
        target_ids = set(target_ids)

        if not target_ids:
            raise ValueError("Empty target catalog")

        expected_keys = {
            (target_id, timestamp)
            for target_id in target_ids
            for timestamp in range(start, end + 1, 60)
        }

        actual_keys = set()

        for row in rows:
            window = row["window_end"]

            if window.utcoffset() is None:
                raise ValueError("Timezone-aware window required")

            actual_keys.add(
                (row["target_id"], window.timestamp())
            )

        if (
            actual_keys != expected_keys
            or len(rows) != len(expected_keys)
        ):
            raise ValueError("Incomplete or duplicate batch")

        with self.connection.transaction():
            with self.connection.cursor() as cursor:

                # Prevent concurrent workers from advancing
                # the same checkpoint simultaneously.
                cursor.execute(
                    """
                    SELECT pg_advisory_xact_lock(
                        hashtextextended(%s, 0)
                    )
                    """,
                    (f"aiops:etl:{source}",),
                )

                current = self.get_checkpoint(source)

                if current != expected_previous:
                    raise RuntimeError(
                        "Checkpoint changed concurrently"
                    )

                cursor.execute(
                    """
                    SELECT COUNT(*)
                    FROM public.features
                    WHERE target_id = ANY(%s)
                      AND window_end BETWEEN %s AND %s
                    """,
                    (
                        list(target_ids),
                        datetime.fromtimestamp(start, tz=timezone.utc),
                        datetime.fromtimestamp(end, tz=timezone.utc),
                    ),
                )
                existing_rows = cursor.fetchone()[0]

                affected = self.upsert_features(rows)
                inserted = max(0, len(rows) - existing_rows)

                cursor.execute(
                    """
                    INSERT INTO public.cursors (
                        source,
                        committed_until,
                        updated_at
                    )
                    VALUES (%s, %s, NOW())
                    ON CONFLICT (source)
                    DO UPDATE SET
                        committed_until =
                            EXCLUDED.committed_until,
                        updated_at = NOW()
                    """,
                    (
                        source,
                        datetime.fromtimestamp(
                            end, tz=timezone.utc
                        ),
                    ),
                )

        return BatchWriteStats(
            inserted_rows=inserted,
            affected_rows=affected,
        )
