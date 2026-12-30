"""Etat en direct des composants de l'architecture (vue "Architecture" de l'interface M4).

None = information indisponible (source injoignable ou pas encore de donnee), jamais "sain".
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class ScrapeTarget(BaseModel):
    job: str
    target_id: str | None
    instance: str
    health: Literal["up", "down", "unknown"]
    last_scrape: datetime | None
    scrape_duration_s: float | None
    interval_s: float | None
    last_error: str | None


class RuleState(BaseModel):
    group: str
    name: str
    state: str = Field(description="inactive, pending ou firing")
    health: str
    active: int = Field(description="Nombre d'alertes actives produites par la regle")


class PrometheusState(BaseModel):
    reachable: bool
    error: str | None = None
    targets: list[ScrapeTarget] = []
    rules: list[RuleState] = []
    head_series: float | None = None
    samples_per_s: float | None = None
    live: dict[str, dict[str, float | None]] = Field(
        default={}, description="Valeurs a 15 s (regles aiops:*) par target_id")
    probe_success: dict[str, float | None] = {}
    probe_ms: dict[str, float] = {}
    etl_cursor_age_s: float | None = None
    etl_stale: float | None = None


class AlertmanagerState(BaseModel):
    reachable: bool
    error: str | None = None
    started_at: datetime | None = None
    active_alerts: int | None = None
    alert_names: list[str] = []


class GrafanaState(BaseModel):
    reachable: bool
    error: str | None = None
    version: str | None = None
    database_ok: bool | None = None


class DatabaseState(BaseModel):
    reachable: bool
    features_last_hour: int | None = None
    features_7d: int | None = None
    results_last_hour: int | None = None
    results_7d: int | None = None
    incidents_active: int | None = None
    incidents_7d: int | None = None
    notifications_24h: int | None = None
    last_feature: datetime | None = None
    last_result: datetime | None = None
    last_notification: datetime | None = None
    worker_cursor: datetime | None = None


class Topology(BaseModel):
    generated_at: datetime
    prometheus: PrometheusState
    alertmanager: AlertmanagerState
    grafana: GrafanaState
    database: DatabaseState
    schema_version: int = 1


class EpisodeMetric(BaseModel):
    metric: str
    peak: float = Field(description="Valeur la plus eloignee de l'habitude pendant l'episode")
    baseline: float | None = Field(description="Mediane de la cible sur la periode analysee")


class EpisodeMl(BaseModel):
    first_at: datetime = Field(description="Premiere minute jugee anormale par le ML (methode prioritaire)")
    method: str
    metrics: list[str]
    minutes: int


class EpisodeIncident(BaseModel):
    incident_id: str
    type: str
    status: str
    opened_at: datetime
    resolved_at: datetime | None
    notified_at: datetime | None = Field(description="Premier recu 'firing' du webhook")
    resolved_notified_at: datetime | None = Field(description="Premier recu 'resolved' du webhook")


class Episode(BaseModel):
    episode_id: str
    target_id: str
    kind: Literal["cpu_pct", "ram_pct", "disk_pct", "latency_ms", "err_pct", "availability", "incident_only"]
    start: datetime = Field(description="Premiere minute observee hors habitude (fin de fenetre UTC)")
    end: datetime
    minutes: int
    metrics: list[EpisodeMetric]
    ml: EpisodeMl | None
    incident: EpisodeIncident | None
    detect_s: float | None = Field(description="Debut -> premiere detection ML")
    incident_s: float | None = Field(description="Debut -> ouverture de l'incident")
    notify_s: float | None = Field(description="Ouverture de l'incident -> notification recue")
    resolve_s: float | None = Field(description="Ouverture -> resolution de l'incident")


class EpisodeSummary(BaseModel):
    episodes: int
    detected_by_ml: int
    with_incident: int
    notified: int
    resolved: int
    median_detect_s: float | None
    median_incident_s: float | None
    median_notify_s: float | None
    median_resolve_s: float | None
    incidents_without_episode: int = 0  # incidents ouverts sans ecart de mesure visible (comptes a part)


class Episodes(BaseModel):
    generated_at: datetime
    days: int
    start: datetime
    end: datetime
    rule: str = Field(description="Regle de reperage des episodes, en clair")
    basis: Literal["operational_inference"] = Field(
        default="operational_inference",
        description="Episodes DEDUITS des mesures par l'API (repere operationnel) : ni verite terrain "
                    "experimentale approuvee, ni base d'une precision / d'un rappel / d'un F1 ; les "
                    "scores scientifiques viennent des rapports d'evaluation qualifies de M3")
    baselines: dict[str, dict[str, float | None]]
    episodes: list[Episode]
    summary: EpisodeSummary
    schema_version: int = 1
