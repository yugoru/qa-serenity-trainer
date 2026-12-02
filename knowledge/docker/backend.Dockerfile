# syntax=docker/dockerfile:1
# Backend knowledge: FastAPI + хранилища + локальные эмбеддинги (torch CPU).
#
# Состав задаётся аргументом KNOWLEDGE_EXTRAS (extras из pyproject.toml):
#   "ml"          - по умолчанию: локальные эмбеддинги и reranker
#   "ml ocr"      - + Docling/EasyOCR для сканов и изображений (образ в разы больше)
#   "ml otel"     - + экспорт трейсов в OpenTelemetry
#   ""            - без локальных моделей (эмбеддинги через API)
FROM ghcr.io/astral-sh/uv:0.13.12 AS uv

FROM python:3.12.16-slim-bookworm AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
ARG KNOWLEDGE_EXTRAS="ml"
WORKDIR /src
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project --extra server \
      $(for e in $KNOWLEDGE_EXTRAS; do printf -- '--extra %s ' "$e"; done)
COPY backend ./backend
COPY knowledge_cli ./knowledge_cli
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable --extra server \
      $(for e in $KNOWLEDGE_EXTRAS; do printf -- '--extra %s ' "$e"; done)

FROM python:3.12.16-slim-bookworm
ARG KNOWLEDGE_EXTRAS="ml"
# Системные библиотеки нужны только OCR-стеку (OpenCV внутри EasyOCR/Docling)
RUN case " $KNOWLEDGE_EXTRAS " in *" ocr "*) \
      apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
      && rm -rf /var/lib/apt/lists/* ;; esac
RUN useradd --system --uid 10001 --create-home knowledge
COPY --from=build /opt/venv /opt/venv
WORKDIR /app
COPY config ./config
COPY eval ./eval
COPY generators ./generators
COPY docker/preload_model.py ./docker/preload_model.py
RUN mkdir -p /app/storage /app/documents /data/hf-cache \
    && chown -R knowledge /app/storage /app/documents /data/hf-cache
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 HF_HOME=/data/hf-cache \
    ANONYMIZED_TELEMETRY=False
USER knowledge
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=5s --start-period=300s --retries=12 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"
CMD ["sh", "-c", "python docker/preload_model.py && exec uvicorn backend.app.main:app --host 0.0.0.0 --port 8000"]
