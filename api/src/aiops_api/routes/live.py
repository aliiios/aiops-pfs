"""Vues "En direct" et "Resultats" de l'interface M4 (lecture seule, jeton de lecture)."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from aiops_api.deps import get_repository
from aiops_api.models.live import History, LiveSnapshot
from aiops_api.models.topology import Episodes, Topology
from aiops_api.repositories.fixture_repository import FixtureRepository
from aiops_api.repositories.live_queries import LIVE_MINUTES
from aiops_api.routes.responses import AUTH_ERRORS, SOURCE_UNAVAILABLE
from aiops_api.security import TARGET_ID_PATTERN, require_role
from aiops_api.services.episodes import build_episodes
from aiops_api.services.live import build_history, build_live
from aiops_api.services.topology import from_environment

_topology = from_environment()

router = APIRouter(
    prefix="/api/v1",
    tags=["live"],
    dependencies=[Depends(require_role("read"))],
    responses=AUTH_ERRORS,
)


@router.get("/live", response_model=LiveSnapshot, responses=SOURCE_UNAVAILABLE)
def live(repo: Annotated[FixtureRepository, Depends(get_repository)]) -> LiveSnapshot:
    """Instantane du pipeline : fraicheur des etapes, etat de chaque cible (60 dernieres minutes),
    decision ML (meme regle que le worker), incident actif, derniers evenements."""
    raw, recent = repo.live_rows()
    return build_live(raw, recent, LIVE_MINUTES)


@router.get(
    "/history",
    response_model=History,
    responses={**SOURCE_UNAVAILABLE, 404: {"description": "Cible inconnue du catalogue"}},
)
def history(
    repo: Annotated[FixtureRepository, Depends(get_repository)],
    target_id: Annotated[str, Query(pattern=TARGET_ID_PATTERN, max_length=64)],
    hours: Annotated[int, Query(ge=1, le=168)] = 24,
    until: Annotated[datetime | None, Query(description="Fin de la periode (ISO 8601 avec fuseau) ; "
                                            "par defaut maintenant")] = None,
) -> History:
    """Courbes agregees (au plus 360 points), decisions ML par periode, incidents et bilan."""
    if until is not None and until.tzinfo is None:
        raise HTTPException(status_code=422, detail="until must include a timezone")
    raw = repo.history_rows(target_id, hours, until)
    if not raw["exists"]:
        raise HTTPException(status_code=404, detail="unknown target")
    return build_history(raw, target_id, hours)


@router.get("/topology", response_model=Topology)
def topology(repo: Annotated[FixtureRepository, Depends(get_repository)]) -> Topology:
    """Etat en direct de chaque composant (Prometheus, Alertmanager, tables du pipeline).

    Toujours 200 : une source injoignable est signalee dans sa section (`reachable=false`)."""
    return _topology.snapshot(repo.db_stats)


@router.get("/episodes", response_model=Episodes, responses=SOURCE_UNAVAILABLE)
def episodes(
    repo: Annotated[FixtureRepository, Depends(get_repository)],
    days: Annotated[int, Query(ge=1, le=7)] = 7,
) -> Episodes:
    """Episodes observes dans les mesures (effets des scenarios) et reaction de la chaine :
    detection ML, incident, notification, resolution, avec les delais."""
    return build_episodes(repo.episode_rows(days), days)
