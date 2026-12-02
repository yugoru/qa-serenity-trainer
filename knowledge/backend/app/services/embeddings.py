"""EmbeddingService — превращает текст в вектора.

Три провайдера:
- local — sentence-transformers на вашей машине (по умолчанию BAAI/bge-m3);
- api   — любой OpenAI-совместимый endpoint эмбеддингов (для слабых машин);
- fake  — детерминированные хэш-вектора для тестов.

КЛАССИЧЕСКАЯ ГРАБЛЯ (задокументирована и в README): модели семейства e5
(intfloat/multilingual-e5-*) обучены с обязательными префиксами
«query: » для запросов и «passage: » для документов. Без префиксов
качество поиска резко падает, причём молча — ошибки не будет,
просто вектора окажутся «не о том». EmbeddingService добавляет
префиксы сам, вызывающему коду думать об этом не нужно.
"""

from __future__ import annotations

from loguru import logger

from backend.app.core.errors import AppError
from backend.app.core.settings import EmbeddingsSettings
from backend.app.services.fakes import FakeEmbedder


def needs_e5_prefixes(model_name: str) -> bool:
    """Модели семейства e5 требуют префиксы query:/passage:."""
    return "e5" in model_name.lower()


class EmbeddingService:
    """Единый интерфейс эмбеддинга для всех провайдеров."""

    def __init__(self, settings: EmbeddingsSettings, api_key: str = ""):
        self.settings = settings
        self.api_key = api_key
        self._local_model = None   # SentenceTransformer, загружается лениво
        self._api_client = None    # openai.OpenAI, создаётся лениво
        self._fake = FakeEmbedder()

    @property
    def model_name(self) -> str:
        return self.settings.active_model

    def embed_texts(self, texts: list[str], kind: str = "passage") -> list[list[float]]:
        """Закодировать тексты. kind: "query" для запросов, "passage" для документов."""
        if not texts:
            return []
        if self.settings.provider == "fake":
            return self._fake.embed_texts(texts, kind)
        if self.settings.provider == "api":
            return self._embed_via_api(texts)
        return self._embed_locally(texts, kind)

    # ── локальные модели (sentence-transformers) ─────────────────────

    def _embed_locally(self, texts: list[str], kind: str) -> list[list[float]]:
        model = self._get_local_model()

        if needs_e5_prefixes(self.settings.model):
            # Та самая грабля: e5 без префиксов ищет заметно хуже
            prefix = "query: " if kind == "query" else "passage: "
            texts = [prefix + text for text in texts]

        vectors = model.encode(
            texts,
            batch_size=self.settings.batch_size,
            normalize_embeddings=self.settings.normalize,
            show_progress_bar=False,
        )
        return [vector.tolist() for vector in vectors]

    def _get_local_model(self):
        if self._local_model is None:
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:
                raise AppError(
                    "Библиотека sentence-transformers не установлена — "
                    "локальные эмбеддинги недоступны.",
                    hint="Установите ML-зависимости: `uv sync --extra ml`, "
                         "запустите в Docker или переключитесь на API-эмбеддинги "
                         "в Настройках → Embeddings.",
                    status_code=500,
                ) from exc
            logger.info("Загрузка модели эмбеддингов: {}", self.settings.model)
            self._local_model = SentenceTransformer(self.settings.model)
        return self._local_model

    # ── API-эмбеддинги (OpenAI-совместимые) ──────────────────────────

    def _embed_via_api(self, texts: list[str]) -> list[list[float]]:
        client = self._get_api_client()
        vectors: list[list[float]] = []
        batch = self.settings.batch_size
        for start in range(0, len(texts), batch):
            try:
                response = client.embeddings.create(
                    model=self.settings.api_model,
                    input=texts[start : start + batch],
                )
            except Exception as exc:
                raise AppError(
                    f"Ошибка API эмбеддингов: {exc}",
                    hint="Проверьте ключ EMBEDDINGS_API_KEY в .env и адрес API "
                         "в Настройках → Embeddings.",
                    status_code=502,
                ) from exc
            vectors.extend(item.embedding for item in response.data)
        return vectors

    def _get_api_client(self):
        if self._api_client is None:
            if not self.api_key:
                raise AppError(
                    "Для API-эмбеддингов нужен ключ, а он не задан.",
                    hint="Добавьте EMBEDDINGS_API_KEY в файл .env "
                         "или переключитесь на локальные эмбеддинги.",
                )
            from openai import OpenAI

            self._api_client = OpenAI(
                base_url=self.settings.api_base_url, api_key=self.api_key
            )
        return self._api_client
