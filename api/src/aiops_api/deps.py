"""Dependances partagees : quelle reserve de donnees l'API utilise.

- AIOPS_DATABASE_URL_FILE ou AIOPS_DATABASE_URL defini -> PostgreSQL (PostgresRepository) ;
- sinon                     -> fichiers JSON d'exemple (FixtureRepository).
"""

import os
from pathlib import Path

from aiops_api.repositories.fixture_repository import FixtureRepository
from aiops_api.repositories.postgres_repository import PostgresRepository

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_FIXTURES_DIR = REPO_ROOT / "contracts" / "fixtures" / "api"


def get_database_url() -> str | None:
    """URL PostgreSQL : AIOPS_DATABASE_URL_FILE (recommande en production : l'URL contient
    le mot de passe) ou AIOPS_DATABASE_URL. Fichier illisible ou vide -> erreur explicite
    (on ne retombe JAMAIS en silence sur les fixtures d'exemple en production)."""
    url_file = os.environ.get("AIOPS_DATABASE_URL_FILE")
    if url_file:
        try:
            url = Path(url_file).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise RuntimeError(f"AIOPS_DATABASE_URL_FILE unreadable: {url_file}") from exc
        if not url:
            raise RuntimeError(f"AIOPS_DATABASE_URL_FILE is empty: {url_file}")
        return url
    return os.environ.get("AIOPS_DATABASE_URL") or None


def get_repository() -> FixtureRepository | PostgresRepository:
    database_url = get_database_url()
    if database_url is not None:
        return PostgresRepository(database_url)
    fixtures_dir = Path(os.environ.get("AIOPS_FIXTURES_DIR", DEFAULT_FIXTURES_DIR))
    return FixtureRepository(fixtures_dir)
