"""Point d'entree de l'API AIOps (M4)."""

import mimetypes
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from aiops_api import log_redaction
from aiops_api.repositories.fixture_repository import SourceUnavailableError
from aiops_api.routes import health, incidents, live, metrics, notifications, results
from aiops_api.security import BodySizeLimitMiddleware, UiSecurityHeadersMiddleware

MAX_BODY_BYTES = 1024 * 1024  # 1 Mio : bien au-dela d'un message Alertmanager de 1000 alertes resumees
UI_DIR = Path(__file__).resolve().parent / "ui"
# Types fixes, independants de /etc/mime.types de l'image : avec "nosniff", un module JS servi avec un
# mauvais type serait refuse par le navigateur.
for _ext, _type in ((".js", "text/javascript"), (".css", "text/css"), (".svg", "image/svg+xml"),
                    (".woff2", "font/woff2")):
    mimetypes.add_type(_type, _ext)



@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Les sorties d'uvicorn existent au demarrage de l'application : filtre pose a ce moment.
    log_redaction.install()
    yield


app = FastAPI(title="AIOps API", version="0.1.0", lifespan=lifespan)
app.add_middleware(BodySizeLimitMiddleware, max_bytes=MAX_BODY_BYTES)
app.add_middleware(UiSecurityHeadersMiddleware, prefix="/ui")

app.include_router(health.router)
app.include_router(results.router)
app.include_router(incidents.router)
app.include_router(metrics.router)
app.include_router(notifications.router)
app.include_router(live.router)

# Interface web M4 (fichiers statiques, aucune donnee) : les donnees viennent de /api/v1/live et
# /api/v1/history avec le jeton de lecture saisi dans la page.
app.mount("/ui", StaticFiles(directory=UI_DIR, html=True), name="ui")


@app.get("/ui", include_in_schema=False)
def ui_root() -> RedirectResponse:
    return RedirectResponse(url="/ui/", status_code=307)


@app.exception_handler(SourceUnavailableError)
def source_unavailable_handler(request: Request, exc: SourceUnavailableError) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": "source unavailable"})
