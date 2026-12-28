"""Stockage PostgreSQL des incidents (worker M4).

Tables (migrations M2 002 + 005) : incidents, incident_events, cursors.
Une fenetre = UNE transaction : les incidents, les evenements et le curseur
sont ecrits ensemble ou pas du tout.
"""

from datetime import datetime

import psycopg
from psycopg.rows import dict_row

from aiops_api.models.incident import Incident
from aiops_api.repositories.incident_store import (
    WORKER_CURSOR,
    IncidentEvent,
    StoredEpisode,
    WorkerLockError,
)
from aiops_api.repositories.pg_resilience import resilient_conninfo

# Verrou consultatif PostgreSQL (advisory lock) de SESSION : un seul worker d'incidents
# a la fois. Il survit aux commit/rollback et disparait avec la connexion (crash = libere).
WORKER_LOCK_KEY = 0x41494F5053_4D34  # "AIOPS" "M4"

_INCIDENT_COLUMNS = (
    "incident_id, target_id, type, severity, status, reason, opened_at, updated_at, "
    "resolved_at, result_id, reopen_count, flapping, normal_streak, last_normal_at"
)

_UPSERT_INCIDENT = f"""
INSERT INTO incidents ({_INCIDENT_COLUMNS})
VALUES (%(incident_id)s, %(target_id)s, %(type)s, %(severity)s, %(status)s, %(reason)s,
        %(opened_at)s, %(updated_at)s, %(resolved_at)s, %(result_id)s, %(reopen_count)s,
        %(flapping)s, %(normal_streak)s, %(last_normal_at)s)
ON CONFLICT (incident_id) DO UPDATE SET
    severity = EXCLUDED.severity,
    status = EXCLUDED.status,
    reason = EXCLUDED.reason,
    updated_at = EXCLUDED.updated_at,
    resolved_at = EXCLUDED.resolved_at,
    result_id = EXCLUDED.result_id,
    reopen_count = EXCLUDED.reopen_count,
    flapping = EXCLUDED.flapping,
    normal_streak = EXCLUDED.normal_streak,
    last_normal_at = EXCLUDED.last_normal_at
"""

_INSERT_EVENT = """
INSERT INTO incident_events (incident_id, ts, event, from_status, to_status, reason, result_id)
VALUES (%(incident_id)s, %(ts)s, %(event)s, %(from_status)s, %(to_status)s,
        %(reason)s, %(result_id)s)
"""

_LOAD_EPISODES = f"""
SELECT {_INCIDENT_COLUMNS}
FROM incidents
WHERE status IN ('open', 'unknown')
   OR (status = 'resolved' AND resolved_at >= %(since)s)
"""

_UPSERT_CURSOR = """
INSERT INTO cursors (source, committed_until, updated_at)
VALUES (%(source)s, %(window)s, NOW())
ON CONFLICT (source) DO UPDATE SET
    committed_until = EXCLUDED.committed_until,
    updated_at = NOW()
"""


WORKER_STATEMENT_TIMEOUT_MS = 30_000


class PostgresIncidentStore:
    def __init__(self, conninfo: str, connect_timeout: int = 5) -> None:
        # Connexion longue (elle tient le verrou du worker) : protegee contre les coupures silencieuses.
        self.conninfo = resilient_conninfo(conninfo, WORKER_STATEMENT_TIMEOUT_MS)
        self.connect_timeout = connect_timeout
        self._conn: psycopg.Connection | None = None
        self._locked = False

    def _connection(self) -> psycopg.Connection:
        if self._conn is None or self._conn.closed:
            self._conn = psycopg.connect(
                self.conninfo, connect_timeout=self.connect_timeout, row_factory=dict_row
            )
            self._locked = False  # nouvelle connexion = verrou a reprendre
        return self._conn

    def acquire_lock(self) -> None:
        """Prend le verrou du worker, sans attendre ; leve WorkerLockError s'il est deja pris."""
        conn = self._connection()
        if self._locked:
            return
        row = conn.execute("SELECT pg_try_advisory_lock(%s) AS ok", (WORKER_LOCK_KEY,)).fetchone()
        conn.commit()  # ne pas laisser de transaction ouverte ; le verrou de session reste
        if not row["ok"]:
            raise WorkerLockError("another incident worker holds the lock")
        self._locked = True

    # --- reprise -------------------------------------------------------
    def get_cursor(self) -> datetime | None:
        row = self._connection().execute(
            "SELECT committed_until FROM cursors WHERE source = %s", (WORKER_CURSOR,)
        ).fetchone()
        return row["committed_until"] if row is not None else None

    def load_episodes(self, resolved_since: datetime) -> list[StoredEpisode]:
        rows = self._connection().execute(_LOAD_EPISODES, {"since": resolved_since}).fetchall()
        return [
            StoredEpisode(
                incident=Incident.model_validate(row),
                normal_streak=row["normal_streak"],
                last_normal_at=row["last_normal_at"],
            )
            for row in rows
        ]

    # --- ecriture dans la transaction en cours --------------------------
    def save(
        self, incident: Incident, normal_streak: int = 0, last_normal_at: datetime | None = None
    ) -> None:
        params = incident.model_dump()
        params["normal_streak"] = normal_streak
        params["last_normal_at"] = last_normal_at
        self._connection().execute(_UPSERT_INCIDENT, params)

    def add_event(self, event: IncidentEvent) -> None:
        self._connection().execute(_INSERT_EVENT, event.__dict__)

    def commit(self, window: datetime) -> None:
        conn = self._connection()
        conn.execute(_UPSERT_CURSOR, {"source": WORKER_CURSOR, "window": window})
        conn.commit()

    def rollback(self) -> None:
        if self._conn is None or self._conn.closed:
            return
        try:
            self._conn.rollback()
        except psycopg.Error:
            self.close()  # connexion cassee : verrou perdu, il sera repris au rechargement

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()  # libere aussi le verrou de session
            self._conn = None
        self._locked = False
