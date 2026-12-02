# syntax=docker/dockerfile:1
# Build context: repository root (see docker-compose.yml), so the product spec can be baked in.
FROM ghcr.io/astral-sh/uv:0.13.12 AS uv

FROM python:3.12.16-slim-bookworm AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src
COPY trainer/pyproject.toml trainer/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY trainer/app ./app
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.12.16-slim-bookworm
RUN useradd --system --uid 10001 --no-create-home serenity
COPY --from=build /opt/venv /opt/venv
COPY product-docs/openapi.yaml /srv/product-docs/openapi.yaml
WORKDIR /srv
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PORT=8080 PRODUCT_DOCS_DIR=/srv/product-docs
USER serenity
EXPOSE 8080
HEALTHCHECK --interval=5s --timeout=3s --start-period=10s --retries=5 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/health', timeout=2)"
CMD ["sh", "-c", "exec uvicorn app.main:create_app --factory --host 0.0.0.0 --port ${PORT} --no-access-log"]
