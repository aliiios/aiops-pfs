"""Transformer un message Alertmanager en recus (un par alerte) -- logique pure.

Deduplication : receipt_key = fingerprint:status:startsAt
- un nouvel essai (retry) ou une repetition (repeat_interval) du MEME etat
  donne la MEME cle -> enregistre une seule fois ;
- "firing" puis "resolved" de la meme alerte -> 2 cles differentes ;
- une alerte qui se redeclenche plus tard a un nouveau startsAt -> nouvelle cle.

Lien avec l'incident (review M1 sur #51) : une notification est rattachee a
l'episode qui etait EN COURS au moment ou l'alerte a demarre (startsAt), pas a
"l'incident actif du moment". Une notification en retard d'un ancien episode n'est
donc jamais rattachee a un episode plus recent. Aucun episode ne couvre startsAt
-> incident_id NULL (mieux vaut aucun lien qu'un lien faux).

Regle de securite (docs/m4/incident-lifecycle.md) : un recu "resolved" ne ferme
JAMAIS un incident. Ce module n'ecrit que dans notifications.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from aiops_api.models.notification import AlertmanagerAlert, AlertmanagerWebhook


@dataclass(frozen=True)
class Receipt:
    receipt_key: str
    alert_key: str
    status: str
    target_id: str | None
    incident_type: str | None
    starts_at: datetime
    payload: dict[str, Any]


# Marge apres la resolution : l'alerte Prometheus peut demarrer juste apres que le
# worker a ferme l'episode (delai de scrape / evaluation des regles).
RESOLVED_GRACE = timedelta(minutes=2)


@dataclass(frozen=True)
class IncidentSpan:
    incident_id: UUID
    opened_at: datetime
    resolved_at: datetime | None


def choose_incident(
    candidates: Iterable[IncidentSpan],
    starts_at: datetime,
    grace: timedelta = RESOLVED_GRACE,
) -> UUID | None:
    """Episode en cours a starts_at (ouvert avant, pas encore resolu) ; sinon None.

    Plusieurs candidats possibles (marge) : le plus recemment ouvert l'emporte.
    """
    covering = [
        c
        for c in candidates
        if c.opened_at <= starts_at
        and (c.resolved_at is None or starts_at <= c.resolved_at + grace)
    ]
    if not covering:
        return None
    return max(covering, key=lambda c: (c.opened_at, str(c.incident_id))).incident_id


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
            starts_at=alert.startsAt.astimezone(timezone.utc),
            payload={
                "alert": alert.model_dump(mode="json"),
                "groupKey": message.groupKey,
                "receiver": message.receiver,
                "externalURL": message.externalURL,
                "version": message.version,
            },
        )
    return list(receipts.values())  # doublons dans un meme message : une seule fois
