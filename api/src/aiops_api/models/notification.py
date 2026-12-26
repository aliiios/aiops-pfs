"""Format du message envoye par Alertmanager a un webhook (version "4").

Reference : https://prometheus.io/docs/alerting/latest/configuration/#webhook_config
Les champs inconnus sont acceptes (extra="allow") : une nouvelle version
d'Alertmanager ne doit pas faire rejeter des notifications.
"""

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class AlertmanagerAlert(BaseModel):
    model_config = ConfigDict(extra="allow")

    status: Literal["firing", "resolved"]
    labels: dict[str, str]
    annotations: dict[str, str] = Field(default_factory=dict)
    startsAt: AwareDatetime
    endsAt: AwareDatetime | None = None
    generatorURL: str | None = None
    fingerprint: str = Field(min_length=1)


class AlertmanagerWebhook(BaseModel):
    model_config = ConfigDict(extra="allow")

    version: str
    groupKey: str
    status: Literal["firing", "resolved"]
    receiver: str
    groupLabels: dict[str, str] = Field(default_factory=dict)
    commonLabels: dict[str, str] = Field(default_factory=dict)
    commonAnnotations: dict[str, str] = Field(default_factory=dict)
    externalURL: str | None = None
    truncatedAlerts: int = 0
    # Borne de securite : un message geant est refuse (422) au lieu d'etre stocke.
    alerts: list[AlertmanagerAlert] = Field(min_length=1, max_length=1000)
