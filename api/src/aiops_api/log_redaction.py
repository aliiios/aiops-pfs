"""Journaux sans secrets (issue #28).

Un filtre pose sur les SORTIES (handlers) des journaux de l'API et du worker remplace par "***"
avant ecriture :
- le mot de passe PostgreSQL (AIOPS_DATABASE_URL ou AIOPS_DATABASE_URL_FILE) et ses morceaux :
  un '@' non encode dans le mot de passe fait apparaitre une partie du mot de passe comme nom
  d'hote dans les erreurs psycopg (cas reproduit dans les tests) ;
- les jetons des roles read et webhook.
Le message ET la trace d'erreur (exception) sont filtres.
"""

import logging
import os
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

from aiops_api.security import load_token

MASK = "***"
MIN_FRAGMENT = 4      # un morceau plus court ne permet pas de retrouver le mot de passe


def _database_url() -> str:
    url = os.environ.get("AIOPS_DATABASE_URL") or ""
    path = os.environ.get("AIOPS_DATABASE_URL_FILE")
    if path:
        try:
            url = Path(path).read_text(encoding="utf-8").strip()
        except OSError:
            pass
    return url


def _password_secrets(url: str) -> list[str]:
    secrets: list[str] = []
    if not url:
        return secrets
    if "://" in url:
        netloc = url.split("://", 1)[1].split("/", 1)[0]
        userinfo = netloc.rsplit("@", 1)[0] if "@" in netloc else ""
        raw = userinfo.split(":", 1)[1] if ":" in userinfo else ""
        try:
            parsed = urlsplit(url).password
        except ValueError:
            parsed = None
        for candidate in (raw, unquote(raw), parsed or ""):
            if candidate:
                secrets.append(candidate)
                secrets += [p for p in re.split(r"[@:/?#]", candidate) if len(p) >= MIN_FRAGMENT]
    else:
        match = re.search(r"password\s*=\s*('(?:[^'\\]|\\.)*'|\S+)", url)
        if match:
            secrets.append(match.group(1).strip("'"))
    return secrets


def collect_secrets() -> list[str]:
    found = _password_secrets(_database_url())
    found += [t for t in (load_token("read"), load_token("webhook")) if t]
    # les plus longs d'abord : un morceau ne doit pas laisser visible le reste du secret
    return sorted({s for s in found if s}, key=len, reverse=True)


def redact(text: str, secrets: list[str]) -> str:
    for secret in secrets:
        text = text.replace(secret, MASK)
    return text


def _redact_value(value, secrets: list[str]):
    """Masque une valeur sans changer son type quand elle ne contient aucun secret."""
    if isinstance(value, str):
        return redact(value, secrets)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    text = str(value)
    cleaned = redact(text, secrets)
    return value if cleaned == text else cleaned


class SecretRedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        secrets = collect_secrets()
        if not secrets:
            return True
        # Forme conservee : uvicorn (journal d'acces) relit record.args comme un tuple.
        if isinstance(record.msg, str):
            record.msg = redact(record.msg, secrets)
        if isinstance(record.args, tuple):
            record.args = tuple(_redact_value(a, secrets) for a in record.args)
        elif isinstance(record.args, dict):
            record.args = {k: _redact_value(v, secrets) for k, v in record.args.items()}
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text, secrets)
        if record.stack_info:
            record.stack_info = redact(record.stack_info, secrets)
        return True


def install(logger_names: tuple[str, ...] = ("", "uvicorn", "uvicorn.error", "uvicorn.access")) -> None:
    """Pose le filtre sur toutes les sorties existantes de ces journaux (idempotent)."""
    for name in logger_names:
        for handler in logging.getLogger(name).handlers:
            if not any(isinstance(f, SecretRedactingFilter) for f in handler.filters):
                handler.addFilter(SecretRedactingFilter())


def install_excepthook(logger_name: str = "aiops.uncaught") -> None:
    """Toute exception non rattrapee passe par le journal filtre (et non par l'affichage brut de
    Python, qui ecrirait la trace sur stderr sans filtre). Fil principal et autres fils.
    Ctrl+C garde le comportement normal (sa trace ne contient aucune donnee)."""
    import sys
    import threading

    logger = logging.getLogger(logger_name)

    def hook(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        logger.critical("uncaught exception", exc_info=(exc_type, exc, tb))

    def thread_hook(args):
        if args.exc_type is SystemExit:
            return
        hook(args.exc_type, args.exc_value, args.exc_traceback)

    sys.excepthook = hook
    threading.excepthook = thread_hook

