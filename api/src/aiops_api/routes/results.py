"""Route des resultats ML."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query

from aiops_api.deps import get_repository
from aiops_api.models.page import Page
from aiops_api.models.result import AnalysisResult
from aiops_api.repositories.fixture_repository import FixtureRepository
from aiops_api.routes.responses import AUTH_ERRORS, SOURCE_UNAVAILABLE
from aiops_api.security import TARGET_ID_PATTERN, require_role
from aiops_api.services.queries import find_results

router = APIRouter(
    prefix="/api/v1",
    tags=["results"],
    dependencies=[Depends(require_role("read"))],
    responses=AUTH_ERRORS,
)


@router.get("/results", response_model=Page[AnalysisResult], responses=SOURCE_UNAVAILABLE)
def list_results(
    repo: Annotated[FixtureRepository, Depends(get_repository)],
    target_id: Annotated[str | None, Query(pattern=TARGET_ID_PATTERN, max_length=64)] = None,
    kind: Literal["anomaly", "forecast"] | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> Page[AnalysisResult]:
    return Page[AnalysisResult](items=find_results(repo, target_id, kind, limit))
