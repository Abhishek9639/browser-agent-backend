# Render build for the API only.
#
# Render's Blueprint spec has no field to select a build stage (`--target`)
# from a multi-stage Dockerfile, and the root Dockerfile's last stage is
# `skyfare`, the demo site, not the API. Rather than reordering the root
# Dockerfile around one host's limitation, this file mirrors it up through
# the `api` stage and stops there. Build context is still the repo root
# (set via render.yaml's dockerContext), so the COPY paths below match the
# root Dockerfile exactly. Keep the two in sync by hand if either changes.

FROM mcr.microsoft.com/playwright/python:v1.63.0-noble AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

COPY --from=ghcr.io/astral-sh/uv:0.9.7 /uv /uvx /usr/local/bin/

WORKDIR /app


FROM base AS deps

COPY pyproject.toml uv.lock ./

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project


FROM base AS api

COPY --from=deps /opt/venv /opt/venv

COPY --chown=pwuser:pwuser alembic.ini ./
COPY --chown=pwuser:pwuser migrations ./migrations
COPY --chown=pwuser:pwuser scripts ./scripts
COPY --chown=pwuser:pwuser demo_sites ./demo_sites
COPY --chown=pwuser:pwuser app ./app
COPY --chown=pwuser:pwuser docker/entrypoint.sh /usr/local/bin/entrypoint.sh

RUN chmod +x /usr/local/bin/entrypoint.sh \
    && mkdir -p /app/storage /app/keys \
    && chown -R pwuser:pwuser /app/storage /app/keys

USER pwuser

ENV STORAGE_DIR=/app/storage \
    JWT_PRIVATE_KEY_PATH=/app/keys/jwt_private.pem \
    JWT_PUBLIC_KEY_PATH=/app/keys/jwt_public.pem

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=4).status == 200 else 1)"

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
