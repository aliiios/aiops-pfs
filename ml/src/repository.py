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
