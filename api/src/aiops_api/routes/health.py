"""Routes de sante.

/health : le processus de l'API est vivant.
/ready  : l'API peut lire sa source de donnees.
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from aiops_api.deps import get_repository
from aiops_api.repositories.fixture_repository import FixtureRepository

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
def ready(repo: Annotated[FixtureRepository, Depends(get_repository)]):
    if repo.is_available():
        return {"status": "ready"}
    return JSONResponse(status_code=503, content={"status": "not_ready"})
