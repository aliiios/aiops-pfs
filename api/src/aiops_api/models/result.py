"""Modele d'un resultat ML (contrat v1 defini par M3 : contracts/result.schema.json)."""

from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field


class AnalysisResult(BaseModel):
    result_id: UUID
    target_id: str = Field(min_length=1)
    window_end: AwareDatetime
    future_ts: AwareDatetime
    kind: Literal["anomaly", "forecast"]
    metric: str = Field(min_length=1)
    method: str = Field(min_length=1)
    score: float | None
    threshold: float | None
    value: float | None
    unit: str = Field(min_length=1)
    horizon_s: Literal[0, 300]
    eta_s: float | None = Field(ge=0)
    model_version: str = Field(min_length=1)
    quality: Literal["valid", "partial", "missing"]
    is_anomaly: bool | None
    breach_predicted: bool | None
