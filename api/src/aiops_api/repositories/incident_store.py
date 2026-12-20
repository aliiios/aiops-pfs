"""Stockage des incidents et de leur historique de transitions.

Deux implementations avec les MEMES methodes :
- InMemoryIncidentStore : en memoire (dev + tests) ;
- PostgresIncidentStore : tables incidents + incident_events + cursors
                          (repositories/postgres_incident_store.py).

Une fenetre = une transaction : save()/add_event() sont mis en attente,
commit(window) les ecrit avec le curseur, rollback() les annule.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from aiops_api.models.incident import Incident

WORKER_CURSOR = "incident_worker"


@dataclass(frozen=True)
class IncidentEvent:
    incident_id: UUID
    ts: datetime
    event: str
    from_status: str
    to_status: str
    reason: str | None
    result_id: UUID | None


@dataclass(frozen=True)
class StoredEpisode:
    """Ce qu'il faut pour reprendre un episode apres un redemarrage."""

    incident: Incident
    normal_streak: int = 0
    last_normal_at: datetime | None = None


class WorkerLockError(RuntimeError):
    """Un autre worker d'incidents tient deja le verrou : celui-ci attend (standby)."""


class IncidentStore(Protocol):
    def acquire_lock(self) -> None: ...
    def get_cursor(self) -> datetime | None: ...
    def load_episodes(self, resolved_since: datetime) -> list[StoredEpisode]: ...
    def save(
        self, incident: Incident, normal_streak: int = 0, last_normal_at: datetime | None = None
    ) -> None: ...
    def add_event(self, event: IncidentEvent) -> None: ...
    def commit(self, window: datetime) -> None: ...
    def rollback(self) -> None: ...


class InMemoryIncidentStore:
    def __init__(self) -> None:
        self._episodes: dict[UUID, StoredEpisode] = {}
        self._events: list[IncidentEvent] = []
        self._cursor: datetime | None = None
        self._pending_episodes: list[StoredEpisode] = []
        self._pending_events: list[IncidentEvent] = []

    # --- reprise -------------------------------------------------------
    def acquire_lock(self) -> None:
        """En memoire : un seul processus par definition, rien a verrouiller."""

    def get_cursor(self) -> datetime | None:
        return self._cursor

    def load_episodes(self, resolved_since: datetime) -> list[StoredEpisode]:
        return [
            ep
            for ep in self._episodes.values()
            if ep.incident.status in ("open", "unknown")
            or (ep.incident.resolved_at is not None and ep.incident.resolved_at >= resolved_since)
        ]

    # --- ecriture (en attente jusqu'au commit) -------------------------
    def save(
        self, incident: Incident, normal_streak: int = 0, last_normal_at: datetime | None = None
    ) -> None:
        self._pending_episodes.append(StoredEpisode(incident, normal_streak, last_normal_at))

    def add_event(self, event: IncidentEvent) -> None:
        self._pending_events.append(event)

    def commit(self, window: datetime) -> None:
        for ep in self._pending_episodes:
            self._episodes[ep.incident.incident_id] = ep
        self._events.extend(self._pending_events)
        self._cursor = window
        self.rollback()

    def rollback(self) -> None:
        self._pending_episodes = []
        self._pending_events = []

    # --- lecture (tests, API) ------------------------------------------
    def get(self, incident_id: UUID) -> Incident | None:
        ep = self._episodes.get(incident_id)
        return ep.incident if ep is not None else None

    def list_incidents(self) -> list[Incident]:
        return [ep.incident for ep in self._episodes.values()]

    def list_events(self) -> list[IncidentEvent]:
        return list(self._events)
