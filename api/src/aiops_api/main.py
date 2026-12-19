"""Point d'entrée de l'API AIOps (M4)."""

from fastapi import FastAPI

from aiops_api.routes import health

app = FastAPI(title="AIOps API", version="0.1.0")

app.include_router(health.router)