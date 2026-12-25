"""Point d'entree de l'API AIOps (M4)."""

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from aiops_api.repositories.fixture_repository import SourceUnavailableError
from aiops_api.routes import health, incidents, metrics, notifications, results
from aiops_api import log_redaction
from aiops_api.security import BodySizeLimitMiddleware

MAX_BODY_BYTES = 1024 * 1024  # 1 Mio : bien au-dela d'un message Alertmanager de 1000 alertes resumees



@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Les sorties d'uvicorn existent au demarrage de l'application : filtre pose a ce moment.
    log_redaction.install()
    yield


app = FastAPI(title="AIOps API", version="0.1.0", lifespan=lifespan)
app.add_middleware(BodySizeLimitMiddleware, max_bytes=MAX_BODY_BYTES)

app.include_router(health.router)
app.include_router(results.router)
app.include_router(incidents.router)
app.include_router(metrics.router)
app.include_router(notifications.router)


@app.exception_handler(SourceUnavailableError)
def source_unavailable_handler(request: Request, exc: SourceUnavailableError) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": "source unavailable"})
