"""Logique metier : filtrer, trier et limiter les donnees de la reserve."""

from aiops_api.models.incident import Incident
from aiops_api.models.result import AnalysisResult
from aiops_api.repositories.fixture_repository import FixtureRepository


def find_results(
    repo: FixtureRepository,
    target_id: str | None,
    kind: str | None,
    limit: int,
) -> list[AnalysisResult]:
    items = repo.list_results()
    if target_id is not None:
        items = [r for r in items if r.target_id == target_id]
    if kind is not None:
        items = [r for r in items if r.kind == kind]
    items.sort(key=lambda r: r.window_end, reverse=True)
    return items[:limit]


def find_incidents(
    repo: FixtureRepository,
    target_id: str | None,
    status: str | None,
    limit: int,
) -> list[Incident]:
    items = repo.list_incidents()
    if target_id is not None:
        items = [i for i in items if i.target_id == target_id]
    if status is not None:
        items = [i for i in items if i.status == status]
    items.sort(key=lambda i: i.opened_at, reverse=True)
    return items[:limit]
