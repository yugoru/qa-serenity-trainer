"""VectorStore — обёртка над ChromaDB.

В Chroma хранятся ТОЛЬКО вектора и id чанков (плюс минимальные метаданные
для фильтров). Полные тексты и метаданные живут в SQLite (models/db.py).

Учебный момент: вектора разных моделей эмбеддингов несовместимы —
это числа в разных «системах координат». Поэтому имя модели записывается
в метаданные Chroma-коллекции, и при несовпадении с текущими настройками
VectorStore честно отказывается работать (EmbeddingModelMismatchError)
и предлагает переиндексировать.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import chromadb
from chromadb.config import Settings as ChromaSettings

from backend.app.core.constants import CHROMA_COLLECTION_NAME
from backend.app.core.errors import EmbeddingModelMismatchError


class VectorStore:
    """Единственная Chroma-коллекция с проверкой модели эмбеддингов."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.mkdir(parents=True, exist_ok=True)
        # anonymized_telemetry=False — принцип проекта: никакой телеметрии
        self._client = chromadb.PersistentClient(
            path=str(self.path),
            settings=ChromaSettings(anonymized_telemetry=False, allow_reset=True),
        )

    # ── коллекция ────────────────────────────────────────────────────

    def _get_collection(self):
        try:
            return self._client.get_collection(CHROMA_COLLECTION_NAME)
        except Exception:
            return None

    def index_model(self) -> str | None:
        """Какой моделью построен текущий индекс (None, если индекса нет)."""
        col = self._get_collection()
        if col is None:
            return None
        return (col.metadata or {}).get("embedding_model")

    def ensure_collection(self, embedding_model: str):
        """Получить коллекцию, проверив совместимость модели эмбеддингов."""
        col = self._get_collection()
        if col is None:
            return self._client.create_collection(
                CHROMA_COLLECTION_NAME,
                metadata={
                    "embedding_model": embedding_model,
                    "hnsw:space": "cosine",  # косинусная близость вместо L2
                },
            )
        stored_model = (col.metadata or {}).get("embedding_model")
        if stored_model and stored_model != embedding_model:
            raise EmbeddingModelMismatchError(stored_model, embedding_model)
        return col

    def reset(self) -> None:
        """Удалить индекс целиком (например, при смене модели эмбеддингов)."""
        try:
            self._client.delete_collection(CHROMA_COLLECTION_NAME)
        except Exception:
            pass  # коллекции могло и не быть — это не ошибка

    # ── записи ───────────────────────────────────────────────────────

    def upsert(
        self,
        embedding_model: str,
        ids: list[str],
        embeddings: list[list[float]],
        metadatas: list[dict[str, Any]],
    ) -> None:
        """Записать вектора чанков (метаданные — только то, что нужно фильтрам)."""
        if not ids:
            return
        col = self.ensure_collection(embedding_model)
        col.upsert(ids=ids, embeddings=embeddings, metadatas=metadatas)

    def delete_by_doc(self, doc_id: str) -> None:
        col = self._get_collection()
        if col is not None:
            col.delete(where={"doc_id": doc_id})

    def delete_ids(self, ids: list[str]) -> None:
        col = self._get_collection()
        if col is not None and ids:
            col.delete(ids=ids)

    def count(self) -> int:
        col = self._get_collection()
        return col.count() if col is not None else 0

    def existing_ids(self, ids: list[str]) -> set[str]:
        """Какие из указанных id уже есть в индексе (для инкрементальности)."""
        col = self._get_collection()
        if col is None or not ids:
            return set()
        result = col.get(ids=ids, include=[])
        return set(result["ids"])

    # ── поиск ────────────────────────────────────────────────────────

    def query(
        self,
        embedding_model: str,
        query_embedding: list[float],
        top_k: int,
        where: dict[str, Any] | None = None,
    ) -> list[tuple[str, float]]:
        """Векторный поиск: вернуть [(chunk_id, score)], score = косинусная близость."""
        col = self.ensure_collection(embedding_model)
        if col.count() == 0:
            return []
        result = col.query(
            query_embeddings=[query_embedding],
            n_results=min(top_k, col.count()),
            where=where or None,
            include=["distances"],
        )
        ids = result["ids"][0]
        distances = result["distances"][0]
        # Chroma с hnsw:space=cosine возвращает косинусное РАССТОЯНИЕ (1 - близость)
        return [(cid, 1.0 - dist) for cid, dist in zip(ids, distances, strict=True)]

    def get_embeddings(self, ids: list[str]) -> dict[str, list[float]]:
        """Вектора по id чанков — нужны для MMR."""
        col = self._get_collection()
        if col is None or not ids:
            return {}
        result = col.get(ids=ids, include=["embeddings"])
        embeddings = result["embeddings"]
        if embeddings is None:
            return {}
        return dict(zip(result["ids"], [list(e) for e in embeddings], strict=True))

    @staticmethod
    def build_where(filters: dict[str, str | None]) -> dict[str, Any] | None:
        """Собрать where-условие Chroma из фильтров (несколько → $and)."""
        active = {k: v for k, v in filters.items() if v}
        if not active:
            return None
        if len(active) == 1:
            key, value = next(iter(active.items()))
            return {key: value}
        return {"$and": [{k: v} for k, v in active.items()]}
