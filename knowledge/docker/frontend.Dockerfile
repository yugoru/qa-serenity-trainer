# Frontend QA RAG Studio: Streamlit (без ML-зависимостей — образ лёгкий)

FROM python:3.12-slim

RUN pip install --no-cache-dir uv

WORKDIR /app

COPY pyproject.toml uv.lock ./
# Только базовые зависимости: streamlit, httpx, pyyaml и компания
RUN uv sync --frozen --no-dev
ENV PATH="/app/.venv/bin:$PATH"

COPY frontend frontend
COPY config config
COPY docs docs
COPY .streamlit .streamlit

EXPOSE 8501

CMD ["streamlit", "run", "frontend/app.py", "--server.port", "8501", "--server.address", "0.0.0.0"]
