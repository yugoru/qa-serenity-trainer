# syntax=docker/dockerfile:1
# UI knowledge (Streamlit) и MCP-сервер по HTTP: без ML-зависимостей.
FROM ghcr.io/astral-sh/uv:0.13.12 AS uv

FROM python:3.12.16-slim-bookworm AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project --extra ui
COPY backend ./backend
COPY knowledge_cli ./knowledge_cli
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable --extra ui

FROM python:3.12.16-slim-bookworm
RUN useradd --system --uid 10001 --create-home knowledge
COPY --from=build /opt/venv /opt/venv
WORKDIR /app
COPY frontend ./frontend
COPY .streamlit ./.streamlit
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1
USER knowledge
EXPOSE 8501 8765
HEALTHCHECK --interval=10s --timeout=5s --start-period=30s --retries=6 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=4)"
CMD ["streamlit", "run", "frontend/app.py", "--server.port", "8501", "--server.address", "0.0.0.0"]
