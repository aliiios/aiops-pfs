"""Point d'entree de l'API AIOps (M4)."""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from aiops_api.repositories.fixture_repository import SourceUnavailableError
from aiops_api.routes import health, incidents, metrics, notifications, results

app = FastAPI(title="AIOps API", version="0.1.0")

app.include_router(health.router)
app.include_router(results.router)
app.include_router(incidents.router)
app.include_router(metrics.router)
app.include_router(notifications.router)


@app.exception_handler(SourceUnavailableError)
def source_unavailable_handler(request: Request, exc: SourceUnavailableError) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": "source unavailable"})
