"""RerankService — переранжирование кандидатов кросс-энкодером.

Обычный поиск сравнивает вектор запроса с векторами чанков, посчитанными
ЗАРАНЕЕ, — быстро, но грубо. Кросс-энкодер читает запрос и чанк ВМЕСТЕ
и оценивает пару точнее, но в сотни раз медленнее. Поэтому стратегия
такая: дешёвый поиск отбирает ~20 кандидатов, дорогой reranker
расставляет их по-настоящему.

Честная цена (она же показана в UI): даже лёгкая модель по умолчанию
(~0.5 ГБ) добавляет время на каждый запрос, а точная
BAAI/bge-reranker-v2-m3 — это ~2.3 ГБ и секунды на CPU.
По умолчанию reranker выключен.
"""

from __future__ import annotations

from loguru import logger

from backend.app.core.errors import AppError


class RerankService:
    """CrossEncoder из sentence-transformers, загружается лениво."""

    def __init__(self, model_name: str):
        self.model_name = model_name
        self._model = None
        import threading

        # Лаборатория шлёт несколько запросов подряд — модель должна
        # загружаться один раз, а не тремя потоками одновременно
        self._lock = threading.Lock()

    def rerank(self, query: str, passages: list[str]) -> list[float]:
        """Оценить пары (запрос, чанк). Больше score — релевантнее."""
        if not passages:
            return []
        model = self._get_model()
        scores = model.predict([(query, passage) for passage in passages])
        return [float(s) for s in scores]

    def _get_model(self):
        with self._lock:
            return self._load_model()

    def _load_model(self):
        if self._model is None:
            try:
                from sentence_transformers import CrossEncoder
            except ImportError as exc:
                raise AppError(
                    "Библиотека sentence-transformers не установлена — "
                    "reranker недоступен.",
                    hint="Установите ML-зависимости (`uv sync --extra ml`) "
                         "или запустите в Docker, либо выключите reranker "
                         "в Настройках → Retrieval.",
                    status_code=500,
                ) from exc
            logger.info("Загрузка модели реранкера: {} (это может занять время)",
                        self.model_name)
            self._model = CrossEncoder(self.model_name)
        return self._model
