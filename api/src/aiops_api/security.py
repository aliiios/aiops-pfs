"""Authentification privee par jeton et roles (issue #28).

Deux roles, deux jetons distincts (fichiers recommandes, jamais dans le depot) :
- read    : routes de lecture /api/v1/*         (AIOPS_READ_TOKEN_FILE ou AIOPS_READ_TOKEN)
- webhook : reception Alertmanager /internal/v1/* (AIOPS_WEBHOOK_TOKEN_FILE ou AIOPS_WEBHOOK_TOKEN)

Reponses (en-tete "Authorization: Bearer <jeton>") :
- 503 : jeton du role non configure, trop court (< 16 caracteres) ou identique a celui d'un autre
        role (les roles ne seraient plus distinguables) : jamais ouvert par defaut ;
- 401 : jeton absent, mal forme ou inconnu ;
- 403 : jeton valide mais d'un autre role.
Comparaison a temps constant avec TOUS les jetons configures (pas de sortie anticipee).
/health, /ready et /metrics restent sans jeton (sondes locales, aucune donnee sensible).
"""

import hmac
import os
from pathlib import Path
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

MIN_TOKEN_LENGTH = 16
# Identifiant de cible accepte en parametre (ex. s1.host, s3.lab-api) : refuse tout le reste (422).
TARGET_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"
ROLES = {
    "read": ("AIOPS_READ_TOKEN_FILE", "AIOPS_READ_TOKEN"),
    "webhook": ("AIOPS_WEBHOOK_TOKEN_FILE", "AIOPS_WEBHOOK_TOKEN"),
}


def load_token(role: str) -> str | None:
    file_var, value_var = ROLES[role]
    token_file = os.environ.get(file_var)
    if token_file:
        try:
            token = Path(token_file).read_text(encoding="utf-8").strip()
        except OSError:
            return None
    else:
        token = (os.environ.get(value_var) or "").strip()
    return token if len(token) >= MIN_TOKEN_LENGTH else None


def configured_tokens() -> dict[str, str | None]:
    return {role: load_token(role) for role in ROLES}


# Schemas de securite publies dans OpenAPI (un par role). Ils servent a DOCUMENTER le contrat ;
# la verification reste celle de require_role (codes 401/403/503 testes un par un).
BEARER_SCHEMES = {
    role: HTTPBearer(
        auto_error=False,
        scheme_name=f"{role}Token",
        description=f"Jeton du role '{role}' : en-tete Authorization: Bearer <jeton>",
    )
    for role in ROLES
}


def require_role(role: str):
    if role not in ROLES:
        raise ValueError(f"unknown role: {role}")

    def dependency(
        request: Request,
        tokens: Annotated[dict[str, str | None], Depends(configured_tokens)],
        _documented: Annotated[HTTPAuthorizationCredentials | None, Security(BEARER_SCHEMES[role])] = None,
    ) -> None:
        authorization = request.headers.get("authorization")
        expected = tokens[role]
        if expected is None or any(t == expected for r, t in tokens.items() if r != role):
            raise HTTPException(status_code=503, detail=f"{role} token not configured")
        scheme, _, given = (authorization or "").partition(" ")
        given = given.strip()
        unauthorized = HTTPException(
            status_code=401, detail="invalid token", headers={"WWW-Authenticate": "Bearer"}
        )
        if scheme.lower() != "bearer" or not given:
            raise unauthorized
        matches = {r: hmac.compare_digest(given.encode(), t.encode()) for r, t in tokens.items() if t}
        if matches.get(role):
            return None
        if any(matches.values()):
            raise HTTPException(status_code=403, detail="token not allowed for this route")
        raise unauthorized

    dependency.__name__ = f"require_{role}_token"
    return dependency


class BodySizeLimitMiddleware:
    """Refuse (413) un corps de requete plus gros que max_bytes, meme sans Content-Length."""

    def __init__(self, app, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared is not None and declared.isdigit() and int(declared) > self.max_bytes:
            return await self._reject(send)
        received = 0
        too_big = False

        async def limited_receive():
            nonlocal received, too_big
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    too_big = True
                    return {"type": "http.disconnect"}
            return message

        response_started = False

        async def guarded_send(message):
            nonlocal response_started
            if too_big and not response_started:
                return
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        await self.app(scope, limited_receive, guarded_send)
        if too_big and not response_started:
            await self._reject(send)

    @staticmethod
    async def _reject(send) -> None:
        body = b'{"detail":"request body too large"}'
        await send({"type": "http.response.start", "status": 413,
                    "headers": [(b"content-type", b"application/json"),
                                (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})


# Interface web : aucune ressource externe, aucun script en ligne, aucune integration dans un cadre.
UI_HEADERS = [
    (
        b"content-security-policy",
        (
            b"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            b"connect-src 'self'; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
        ),
    ),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"cache-control", b"no-cache"),
]


class UiSecurityHeadersMiddleware:
    """Ajoute les en-tetes de securite aux reponses sous `prefix` (pages statiques de l'interface)."""

    def __init__(self, app, prefix: str) -> None:
        self.app = app
        self.prefix = prefix

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith(self.prefix):
            await self.app(scope, receive, send)
            return

        async def with_headers(message):
            if message["type"] == "http.response.start":
                names = {name for name, _ in UI_HEADERS}
                message["headers"] = [h for h in message.get("headers", []) if h[0] not in names] + UI_HEADERS
            await send(message)

        await self.app(scope, receive, with_headers)
