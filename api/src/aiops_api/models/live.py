"""Modeles des vues "En direct" et "Resultats" de l'interface M4 (lecture seule).

Regle de tout le projet : une donnee absente reste absente (None / "missing"),
jamais un zero ni un etat sain invente.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

Freshness = Literal["fresh", "late", "stale", "missing"]
Decision = Literal["anomaly", "normal", "missing"]


class Stage(BaseModel):
    """Une etape du pipeline (collecte, ML, worker, alertes) et sa fraicheur."""

    key: Literal["collect", "ml", "worker", "alerting"]
    label: str
    owner: Literal["M1+M2", "M3", "M4"]
    last_at: datetime | None = Field(description="Dernier instant traite par l'etape (UTC)")
    age_s: float | None = Field(description="Secondes depuis last_at ; None si jamais vu")
    freshness: Freshness
    detail: str


class MetricPoint(BaseModel):
    t: datetime
    v: float | None


class MlDecision(BaseModel):
    metric: str
    decision: Decision
    method: str | None
    window_end: datetime | None


Notification = Literal["received", "pending", "late"]


class ActiveIncident(BaseModel):
    incident_id: str
    type: str
    severity: str
    status: Literal["open", "unknown"]
    opened_at: datetime
    reopen_count: int
    flapping: bool
    last_opened_at: datetime = Field(
        description="derniere ouverture ou reouverture (opened_at garde la premiere lors d'une reouverture)")
    notification: Notification = Field(
        description="received : notification 'firing' recue depuis la derniere (re)ouverture ; pending : "
                    "pas encore, dans le delai normal ; late : pas de notification au-dela de ce delai")
    notified_at: datetime | None = Field(
        description="premiere notification 'firing' recue depuis la derniere (re)ouverture")


class TargetLive(BaseModel):
    target_id: str
    hostname: str
    kind: str
    window_end: datetime | None
    quality: str | None
    values: dict[str, float | None]
    series: dict[str, list[MetricPoint]] = Field(description="60 dernieres minutes, une valeur par minute")
    ml: list[MlDecision] = Field(description="decision par metrique (MAD, seuil statique...)")
    ml_global: MlDecision | None = Field(
        description="decision globale de la cible (Isolation Forest, metric 'multivariate'), jamais "
                    "recopiee sur les metriques individuelles ; None si la cible n'en a aucune recente")
    incident: ActiveIncident | None


class FeedEvent(BaseModel):
    at: datetime
    kind: Literal["incident_opened", "incident_resolved", "notification_firing", "notification_resolved"]
    target_id: str | None
    type: str | None = Field(default=None, description="Type d'incident concerne (ex. anomaly:cpu_pct)")
    label: str


class LiveSnapshot(BaseModel):
    generated_at: datetime
    pipeline: list[Stage]
    targets: list[TargetLive]
    events: list[FeedEvent]
    schema_version: int = 1


class HistoryPoint(BaseModel):
    """Un intervalle agrege ; None = aucune mesure de cette metrique dans l'intervalle."""

    t: datetime
    cpu_avg: float | None
    cpu_max: float | None
    ram_avg: float | None
    ram_max: float | None
    disk_avg: float | None
    disk_max: float | None
    net_rx_avg: float | None
    net_rx_max: float | None
    net_tx_avg: float | None
    net_tx_max: float | None
    net_err_avg: float | None
    net_err_max: float | None
    latency_avg: float | None
    latency_max: float | None
    err_avg: float | None
    err_max: float | None
    availability_avg: float | None
    availability_min: float | None
    valid_ratio: float | None


class AnomalyBucket(BaseModel):
    t: datetime
    metric: str
    anomaly: int
    normal: int
    missing: int


class IncidentSpan(BaseModel):
    incident_id: str
    type: str
    severity: str
    status: str
    opened_at: datetime
    resolved_at: datetime | None


class HistoryStats(BaseModel):
    minutes_expected: int
    minutes_received: int
    minutes_valid: int
    anomaly_minutes: int
    incidents: int
    incidents_resolved: int
    mean_incident_duration_s: float | None
    notifications: int


class History(BaseModel):
    target_id: str
    hours: int
    step_s: int
    start: datetime
    end: datetime
    points: list[HistoryPoint]
    anomalies: list[AnomalyBucket]
    incidents: list[IncidentSpan]
    stats: HistoryStats
    schema_version: int = 1
