# Image de l'API AIOps (M4) : sert aussi au worker d'incidents (meme code, autre commande).
# Construction depuis la racine du depot :
#   docker build -f api/Dockerfile -t aiops-api:dev .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

# uv epingle (meme gestionnaire que l'equipe) ; aucun outil de dev dans l'image
RUN pip install --no-cache-dir "uv==0.11.32"

WORKDIR /app/api

# 1) dependances seules (couche mise en cache tant que uv.lock ne change pas)
COPY api/pyproject.toml api/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

# 2) code de l'application
COPY api/src ./src

# Utilisateur sans privileges (jamais root dans le conteneur)
RUN useradd --system --uid 10001 --no-create-home aiops
USER 10001

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).status == 200 else 1)"]

# Par defaut : l'API. Le worker utilise la meme image avec une autre commande (compose).
CMD ["uvicorn", "--app-dir", "src", "aiops_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--no-server-header"]
