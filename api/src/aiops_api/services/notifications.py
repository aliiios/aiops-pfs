"""Transformer un message Alertmanager en recus (un par alerte) -- logique pure.

Deduplication : receipt_key = fingerprint:status:startsAt
- un nouvel essai (retry) ou une repetition (repeat_interval) du MEME etat
  donne la MEME cle -> enregistre une seule fois ;
- "firing" puis "resolved" de la meme alerte -> 2 cles differentes ;
- une alerte qui se redeclenche plus tard a un nouveau startsAt -> nouvelle cle.

Regle de securite (docs/m4/incident-lifecycle.md) : un recu "resolved" ne ferme
JAMAIS un incident. Ce module n'ecrit que dans notifications.
"""

from dataclasses import dataclass
from datetime import timezone
from typing import Any

from aiops_api.models.notification import AlertmanagerAlert, AlertmanagerWebhook


@dataclass(frozen=True)
class Receipt:
    receipt_key: str
    alert_key: str
    status: str
    target_id: str | None
    incident_type: str | None
    payload: dict[str, Any]


def receipt_key(alert: AlertmanagerAlert) -> str:
    starts = alert.startsAt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return f"{alert.fingerprint}:{alert.status}:{starts}"


def to_receipts(message: AlertmanagerWebhook) -> list[Receipt]:
    receipts: dict[str, Receipt] = {}
    for alert in message.alerts:
        key = receipt_key(alert)
        receipts[key] = Receipt(
            receipt_key=key,
            alert_key=alert.fingerprint,
            status=alert.status,
            target_id=alert.labels.get("target_id"),
            incident_type=alert.labels.get("type"),
            payload={
                "alert": alert.model_dump(mode="json"),
                "groupKey": message.groupKey,
                "receiver": message.receiver,
                "externalURL": message.externalURL,
                "version": message.version,
            },
        )
    return list(receipts.values())  # doublons dans un meme message : une seule fois
