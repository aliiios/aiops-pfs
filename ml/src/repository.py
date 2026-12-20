from datetime import UTC, datetime, timedelta

from psycopg import Connection
from psycopg.rows import dict_row


def _validate_minute(value: datetime) -> None:
    """Require a UTC-aligned one-minute window."""
    if not isinstance(value, datetime):
        raise TypeError("Window end must be a datetime")

    if value.utcoffset() != timedelta(0):
        raise ValueError("Window end must be UTC")

    if value.second or value.microsecond:
        raise ValueError("Window end must be minute aligned")


def _normalize_row(row: dict) -> dict:
    """Normalize database timestamps to UTC."""
    result = dict(row)

    for name in ("window_end", "ingested_at"):
        result[name] = result[name].astimezone(UTC)

    return result


class PostgresRepository:
    """Access the shared AIOps PostgreSQL schema."""

    def __init__(self, connection: Connection):
        self.connection = connection

    def fetch_enabled_targets(self) -> list[str]:
        """Return the currently monitored target identifiers."""
        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute("""
                SELECT target_id
                FROM public.targets
                WHERE enabled
                ORDER BY target_id
            """)

            return [row["target_id"] for row in cursor.fetchall()]

    def fetch_windows(
        self,
        window_end: datetime,
    ) -> list[dict]:
        """Read feature windows ending at an exact UTC minute."""
        _validate_minute(window_end)

        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT f.*
                FROM public.features AS f
                JOIN public.targets AS t
                    ON t.target_id = f.target_id
                WHERE t.enabled
                  AND f.window_end = %s
                ORDER BY f.target_id
                """,
                (window_end,),
            )

            return [_normalize_row(row) for row in cursor.fetchall()]

    def fetch_history(
        self,
        target_id: str,
        window_end: datetime,
        *,
        previous_samples: int,
    ) -> list[dict]:
        """Read the preceding minute windows for one target."""
        _validate_minute(window_end)

        if type(previous_samples) is not int:
            raise TypeError("Previous samples must be an integer")

        if previous_samples < 1:
            raise ValueError("Previous samples must be positive")

        start = window_end - timedelta(minutes=previous_samples)

        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT f.*
                FROM public.features AS f
                JOIN public.targets AS t
                    ON t.target_id = f.target_id
                WHERE t.enabled
                  AND f.target_id = %s
                  AND f.window_end >= %s
                  AND f.window_end < %s
                ORDER BY f.window_end ASC
                """,
                (target_id, start, window_end),
            )

            return [_normalize_row(row) for row in cursor.fetchall()]

    def upsert_results(self, results: list[dict]) -> int:
        """Persist analysis results without downgrading quality."""
        if not results:
            return 0

        affected = 0

        with self.connection.cursor() as cursor:
            for result in results:
                cursor.execute(
                    """
                    INSERT INTO public.analysis_results AS stored (
                        result_id,
                        target_id,
                        window_end,
                        future_ts,
                        model_version,
                        kind,
                        metric,
                        method,
                        unit,
                        quality,
                        score,
                        value,
                        threshold,
                        eta_s,
                        horizon_s,
                        is_anomaly,
                        breach_predicted
                    )
                    VALUES (
                        %(result_id)s::uuid,
                        %(target_id)s,
                        %(window_end)s::timestamptz,
                        %(future_ts)s::timestamptz,
                        %(model_version)s,
                        %(kind)s,
                        %(metric)s,
                        %(method)s,
                        %(unit)s,
                        %(quality)s,
                        %(score)s,
                        %(value)s,
                        %(threshold)s,
                        %(eta_s)s,
                        %(horizon_s)s,
                        %(is_anomaly)s,
                        %(breach_predicted)s
                    )
                    ON CONFLICT (
                        target_id,
                        window_end,
                        model_version,
                        kind,
                        metric,
                        method,
                        horizon_s
                    )
                    DO UPDATE SET
                        future_ts = EXCLUDED.future_ts,
                        unit = EXCLUDED.unit,
                        quality = EXCLUDED.quality,
                        score = EXCLUDED.score,
                        value = EXCLUDED.value,
                        threshold = EXCLUDED.threshold,
                        eta_s = EXCLUDED.eta_s,
                        is_anomaly = EXCLUDED.is_anomaly,
                        breach_predicted = EXCLUDED.breach_predicted
                    WHERE
                        CASE EXCLUDED.quality
                            WHEN 'valid' THEN 2
                            WHEN 'partial' THEN 1
                            ELSE 0
                        END
                        >=
                        CASE stored.quality
                            WHEN 'valid' THEN 2
                            WHEN 'partial' THEN 1
                            ELSE 0
                        END
                    AND ROW(
                        stored.future_ts,
                        stored.unit,
                        stored.quality,
                        stored.score,
                        stored.value,
                        stored.threshold,
                        stored.eta_s,
                        stored.is_anomaly,
                        stored.breach_predicted
                    ) IS DISTINCT FROM ROW(
                        EXCLUDED.future_ts,
                        EXCLUDED.unit,
                        EXCLUDED.quality,
                        EXCLUDED.score,
                        EXCLUDED.value,
                        EXCLUDED.threshold,
                        EXCLUDED.eta_s,
                        EXCLUDED.is_anomaly,
                        EXCLUDED.breach_predicted
                    )
                    """,
                    result,
                )

                affected += cursor.rowcount

        return affected
