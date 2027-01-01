FROM python:3.12-slim AS builder

ARG UV_VERSION

ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy

WORKDIR /app/ml

RUN test -n "$UV_VERSION" && \
    pip install --no-cache-dir "uv==$UV_VERSION"

COPY pyproject.toml uv.lock ./

RUN uv sync --locked --no-dev --no-install-project


FROM python:3.12-slim

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/tmp

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv

COPY src/ /app/ml/src/
COPY configs/ /app/ml/configs/

# Normalize source permissions independently of the build context umask.
RUN chmod -R a+rX,go-w /app/ml/src /app/ml/configs

RUN groupadd --gid 10001 aiops && \
    useradd --uid 10001 --gid 10001 \
    --no-create-home aiops

USER 10001:10001

EXPOSE 9108

ENTRYPOINT ["python", "-m", "ml.src.main"]
CMD ["--help"]
