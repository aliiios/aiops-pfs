"""Dependances partagees : quelle reserve de donnees l'API utilise.

- AIOPS_DATABASE_URL defini -> PostgreSQL (PostgresRepository) ;
- sinon                     -> fichiers JSON d'exemple (FixtureRepository).
"""

import os
from pathlib import Path

from aiops_api.repositories.fixture_repository import FixtureRepository
from aiops_api.repositories.postgres_repository import PostgresRepository

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_FIXTURES_DIR = REPO_ROOT / "contracts" / "fixtures" / "api"


def get_database_url() -> str | None:
    return os.environ.get("AIOPS_DATABASE_URL") or None


def get_repository() -> FixtureRepository | PostgresRepository:
    database_url = get_database_url()
    if database_url is not None:
        return PostgresRepository(database_url)
    fixtures_dir = Path(os.environ.get("AIOPS_FIXTURES_DIR", DEFAULT_FIXTURES_DIR))
    return FixtureRepository(fixtures_dir)
