"""Stockage des recus de notification Alertmanager (table notifications, migration 002).

record() renvoie (nouveaux, doublons). Un doublon (meme receipt_key) est ignore
sans erreur : c'est ce qui rend le webhook idempotent face aux retries.
L'incident lie est l'episode (target_id, type) en cours au moment ou l'alerte a
demarre (services/notifications.choose_incident). Aucune ecriture dans incidents.
"""

from typing import Protocol

import psycopg
from psycopg.types.json import Jsonb

from aiops_api.repositories.fixture_repository import SourceUnavailableError
from aiops_api.services.notifications import IncidentSpan, Receipt, choose_incident


class NotificationStore(Protocol):
    def record(self, receipts: list[Receipt]) -> tuple[int, int]: ...


class InMemoryNotificationStore:
    def __init__(self) -> None:
        self.receipts: dict[str, Receipt] = {}

    def record(self, receipts: list[Receipt]) -> tuple[int, int]:
        new = 0
        for r in receipts:
            if r.receipt_key not in self.receipts:
                self.receipts[r.receipt_key] = r
                new += 1
        return new, len(receipts) - new


_FIND_CANDIDATES = """
SELECT incident_id, opened_at, resolved_at FROM incidents
WHERE target_id = %(target_id)s AND type = %(type)s
  AND opened_at <= %(starts_at)s
ORDER BY opened_at DESC
LIMIT 20
"""

_INSERT_RECEIPT = """
INSERT INTO notifications (receipt_key, incident_id, alert_key, status, payload)
VALUES (%(receipt_key)s, %(incident_id)s, %(alert_key)s, %(status)s, %(payload)s)
ON CONFLICT (receipt_key) DO NOTHING
"""


class PostgresNotificationStore:
    def __init__(self, conninfo: str, connect_timeout: int = 3) -> None:
        self.conninfo = conninfo
        self.connect_timeout = connect_timeout

    def record(self, receipts: list[Receipt]) -> tuple[int, int]:
        try:
            with psycopg.connect(self.conninfo, connect_timeout=self.connect_timeout) as conn:
                new = 0
                for r in receipts:
                    incident_id = None
                    if r.target_id and r.incident_type:
                        rows = conn.execute(
                            _FIND_CANDIDATES,
                            {"target_id": r.target_id, "type": r.incident_type,
                             "starts_at": r.starts_at},
                        ).fetchall()
                        incident_id = choose_incident(
                            (IncidentSpan(*row) for row in rows), r.starts_at
                        )
                    cur = conn.execute(
                        _INSERT_RECEIPT,
                        {
                            "receipt_key": r.receipt_key,
                            "incident_id": incident_id,
                            "alert_key": r.alert_key,
                            "status": r.status,
                            "payload": Jsonb(r.payload),
                        },
                    )
                    new += cur.rowcount
                # sortie du "with" : COMMIT (tout le message ou rien)
        except psycopg.Error as exc:
            raise SourceUnavailableError(f"database error: {type(exc).__name__}") from exc
        return new, len(receipts) - new
