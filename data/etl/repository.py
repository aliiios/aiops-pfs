"""PostgreSQL repository for AIOps feature windows."""

from collections.abc import Iterable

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
