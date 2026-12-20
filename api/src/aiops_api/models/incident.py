"""Modele d'un incident (cycle de vie : docs/m4/incident-lifecycle.md)."""

from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field


class Incident(BaseModel):
    incident_id: UUID
    target_id: str = Field(min_length=1)
    type: str = Field(min_length=1)
    severity: Literal["warning", "critical"]
    status: Literal["open", "unknown", "resolved"]
    reason: str = Field(min_length=1)
    opened_at: AwareDatetime
    updated_at: AwareDatetime
    resolved_at: AwareDatetime | None = None
    result_id: UUID | None = None
    reopen_count: int = Field(default=0, ge=0)
    flapping: bool = False
