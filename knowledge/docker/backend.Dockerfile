# Backend QA RAG Studio: FastAPI + полный ML-стек
# (sentence-transformers, Docling, EasyOCR — поэтому образ большой, ~7 ГБ)

FROM python:3.12-slim

# Системные библиотеки для OpenCV (внутри EasyOCR/Docling) и PyMuPDF
RUN apt-get update && apt-get install -y --no-install-recommends \
        libgl1 libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv

WORKDIR /app

# Сначала только манифесты — слой с зависимостями кэшируется между сборками
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --extra ml --extra parsing
ENV PATH="/app/.venv/bin:$PATH"

# Код и данные приложения
COPY backend backend
COPY config config
COPY examples examples
COPY docker/preload_model.py docker/preload_model.py

# Кэш моделей HuggingFace живёт в volume (см. docker-compose.yml):
# модель эмбеддингов скачивается ОДИН раз при первом старте
ENV HF_HOME=/data/hf-cache

EXPOSE 8000

# Предзагрузка модели эмбеддингов, затем API
CMD ["sh", "-c", "python docker/preload_model.py && uvicorn backend.app.main:app --host 0.0.0.0 --port 8000"]
