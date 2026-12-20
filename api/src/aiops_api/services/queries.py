"""Logique metier : filtrer, trier et limiter les donnees de la reserve.

Le filtrage, le tri et la limite sont delegues au repository :
- FixtureRepository : en Python (petits fichiers d'exemple) ;
- PostgresRepository : en SQL (WHERE / ORDER BY / LIMIT), pour ne JAMAIS charger
  toute la table analysis_results en memoire (environ 50 000 lignes par jour).
"""

from typing import Protocol

from aiops_api.models.incident import Incident
from aiops_api.models.result import AnalysisResult


class QueryableRepository(Protocol):
    def query_results(
        self, target_id: str | None, kind: str | None, limit: int
    ) -> list[AnalysisResult]: ...

    def query_incidents(
        self, target_id: str | None, status: str | None, limit: int
    ) -> list[Incident]: ...


def find_results(
    repo: QueryableRepository,
    target_id: str | None,
    kind: str | None,
    limit: int,
) -> list[AnalysisResult]:
    return repo.query_results(target_id=target_id, kind=kind, limit=limit)


def find_incidents(
    repo: QueryableRepository,
    target_id: str | None,
    status: str | None,
    limit: int,
) -> list[Incident]:
    return repo.query_incidents(target_id=target_id, status=status, limit=limit)
