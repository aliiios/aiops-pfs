"""Stockage des incidents et de leur historique de transitions.

InMemoryIncidentStore : version en memoire (dev + tests).
Une version PostgreSQL (tables incidents + incident_events) la remplacera au J4,
avec les memes methodes.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from aiops_api.models.incident import Incident


@dataclass(frozen=True)
class IncidentEvent:
    incident_id: UUID
    ts: datetime
    event: str
    from_status: str
    to_status: str
    reason: str | None
    result_id: UUID | None


class InMemoryIncidentStore:
    def __init__(self) -> None:
        self._incidents: dict[UUID, Incident] = {}
        self._events: list[IncidentEvent] = []

    def save(self, incident: Incident) -> None:
        self._incidents[incident.incident_id] = incident

    def add_event(self, event: IncidentEvent) -> None:
        self._events.append(event)

    def get(self, incident_id: UUID) -> Incident | None:
        return self._incidents.get(incident_id)

    def list_incidents(self) -> list[Incident]:
        return list(self._incidents.values())

    def list_events(self) -> list[IncidentEvent]:
        return list(self._events)
