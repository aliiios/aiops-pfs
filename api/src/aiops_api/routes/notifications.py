"""Webhook prive Alertmanager -> API : POST /internal/v1/notifications.

Securite :
- jeton obligatoire : en-tete "Authorization: Bearer <jeton>" ;
- le jeton vient de AIOPS_WEBHOOK_TOKEN_FILE (fichier, recommande) ou AIOPS_WEBHOOK_TOKEN ;
- aucun jeton configure, ou jeton de moins de 16 caracteres -> 503 pour TOUT le monde
  (on ne fonctionne jamais "ouvert", ni avec un jeton devinable) ;
- comparaison en temps constant (hmac.compare_digest).

Codes renvoyes (Alertmanager reessaie sur 5xx, pas sur 4xx) :
- 200 {"received": n, "duplicates": d}
- 401 jeton absent ou faux
- 422 message mal forme
- 503 jeton non configure, ou base injoignable (-> Alertmanager reessaiera)

Route interne : absente du contrat public (contracts/openapi.json).
"""

import hmac
import os
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException

from aiops_api.deps import get_database_url
from aiops_api.models.notification import AlertmanagerWebhook
from aiops_api.repositories.notification_store import (
    InMemoryNotificationStore,
    NotificationStore,
    PostgresNotificationStore,
)
from aiops_api.services.notifications import to_receipts

router = APIRouter(prefix="/internal/v1", tags=["internal"], include_in_schema=False)

# Un jeton trop court se devine : il est refuse comme s'il n'etait pas configure (503).
MIN_TOKEN_LENGTH = 16

_memory_store = InMemoryNotificationStore()  # mode dev, sans base


def get_notification_store() -> NotificationStore:
    database_url = get_database_url()
    if database_url is not None:
        return PostgresNotificationStore(database_url)
    return _memory_store


def get_webhook_token() -> str | None:
    token_file = os.environ.get("AIOPS_WEBHOOK_TOKEN_FILE")
    if token_file:
        try:
            token = Path(token_file).read_text(encoding="utf-8").strip()
        except OSError:
            return None
    else:
        token = (os.environ.get("AIOPS_WEBHOOK_TOKEN") or "").strip()
    if len(token) < MIN_TOKEN_LENGTH:
        return None  # absent ou trop court : le webhook refuse tout (503)
    return token


def require_webhook_token(
    expected: Annotated[str | None, Depends(get_webhook_token)],
    authorization: Annotated[str | None, Header()] = None,
) -> None:
    if expected is None:
        raise HTTPException(status_code=503, detail="webhook token not configured")
    scheme, _, given = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(
        given.strip().encode(), expected.encode()
    ):
        raise HTTPException(
            status_code=401, detail="invalid token", headers={"WWW-Authenticate": "Bearer"}
        )


@router.post("/notifications", dependencies=[Depends(require_webhook_token)])
def receive_notifications(
    message: AlertmanagerWebhook,
    store: Annotated[NotificationStore, Depends(get_notification_store)],
) -> dict[str, int]:
    receipts = to_receipts(message)
    new, duplicates = store.record(receipts)
    return {"received": new, "duplicates": duplicates}
