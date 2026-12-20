"""Routes de sante.

/health : le processus de l'API est vivant.
/ready  : l'API peut lire une source de donnees VALIDE.
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from aiops_api.deps import get_repository
from aiops_api.repositories.fixture_repository import FixtureRepository
from aiops_api.routes.responses import NOT_READY

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready", responses=NOT_READY)
def ready(repo: Annotated[FixtureRepository, Depends(get_repository)]):
    if repo.is_available():
        return {"status": "ready"}
    return JSONResponse(status_code=503, content={"status": "not_ready"})
