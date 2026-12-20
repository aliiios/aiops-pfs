"""Dependances partagees : quelle reserve de donnees l'API utilise."""

import os
from pathlib import Path

from aiops_api.repositories.fixture_repository import FixtureRepository

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_FIXTURES_DIR = REPO_ROOT / "contracts" / "fixtures" / "api"


def get_repository() -> FixtureRepository:
    fixtures_dir = Path(os.environ.get("AIOPS_FIXTURES_DIR", DEFAULT_FIXTURES_DIR))
    return FixtureRepository(fixtures_dir)
