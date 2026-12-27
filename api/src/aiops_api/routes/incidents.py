"""Route des incidents."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query

from aiops_api.deps import get_repository
from aiops_api.models.incident import Incident
from aiops_api.models.page import Page
from aiops_api.repositories.fixture_repository import FixtureRepository
from aiops_api.routes.responses import AUTH_ERRORS, SOURCE_UNAVAILABLE
from aiops_api.security import TARGET_ID_PATTERN, require_role
from aiops_api.services.queries import find_incidents

router = APIRouter(
    prefix="/api/v1",
    tags=["incidents"],
    dependencies=[Depends(require_role("read"))],
    responses=AUTH_ERRORS,
)


@router.get("/incidents", response_model=Page[Incident], responses=SOURCE_UNAVAILABLE)
def list_incidents(
    repo: Annotated[FixtureRepository, Depends(get_repository)],
    target_id: Annotated[str | None, Query(pattern=TARGET_ID_PATTERN, max_length=64)] = None,
    status: Literal["open", "unknown", "resolved"] | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> Page[Incident]:
    return Page[Incident](items=find_incidents(repo, target_id, status, limit))
