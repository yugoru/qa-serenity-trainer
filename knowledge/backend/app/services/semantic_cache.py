"""SemanticCache — кэш ответов по смыслу вопроса.

Идея (см. ADR-002): прежде чем гонять полный конвейер, проверить —
не отвечали ли мы уже на почти такой же вопрос. Вопросы сравниваются
не по буквам, а по векторной близости: «Кто построил маяк?» и
«кем был построен маяк» — это один и тот же вопрос.

Правила честности:
- порог близости высокий (0.97): кэш срабатывает только на действительно
  тот же вопрос, а не на «похожий»;
- кэш живёт, пока не изменился индекс: любая индексация или удаление
  документа очищает его — устаревший ответ хуже медленного;
- ответ из кэша помечается в UI, и его всегда можно переспросить заново.

Хранение — отдельная Chroma-коллекция (storage/qa_cache): вектор вопроса,
текст ответа и citations. Смена модели эмбеддингов просто сбрасывает кэш
(в отличие от основного индекса, тут нечего переиндексировать).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import chromadb
from chromadb.config import Settings as ChromaSettings
from loguru import logger

COLLECTION_NAME = "qa_cache"

# Вопрос считается «тем же самым» при близости не ниже этого порога
DEFAULT_THRESHOLD = 0.97


class SemanticCache:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.mkdir(parents=True, exist_ok=True)
        self._client = chromadb.PersistentClient(
            path=str(self.path),
            settings=ChromaSettings(anonymized_telemetry=False, allow_reset=True),
        )

    # ── коллекция ────────────────────────────────────────────────────

    def _collection(self, embedding_model: str):
        try:
            col = self._client.get_collection(COLLECTION_NAME)
        except Exception:
            col = None
        if col is not None:
            stored_model = (col.metadata or {}).get("embedding_model")
            if stored_model != embedding_model:
                # Кэш другой модели бесполезен — просто начинаем заново
                self.clear()
                col = None
        if col is None:
            col = self._client.create_collection(
                COLLECTION_NAME,
                metadata={"embedding_model": embedding_model, "hnsw:space": "cosine"},
            )
        return col

    # ── операции ─────────────────────────────────────────────────────

    def lookup(
        self,
        question_embedding: list[float],
        embedding_model: str,
        threshold: float = DEFAULT_THRESHOLD,
    ) -> dict[str, Any] | None:
        """Найти сохранённый ответ на «тот же» вопрос (или None)."""
        col = self._collection(embedding_model)
        if col.count() == 0:
            return None
        result = col.query(
            query_embeddings=[question_embedding],
            n_results=1,
            include=["documents", "metadatas", "distances"],
        )
        if not result["ids"][0]:
            return None
        similarity = 1.0 - result["distances"][0][0]
        if similarity < threshold:
            return None
        metadata = result["metadatas"][0][0]
        return {
            "answer": result["documents"][0][0],
            "citations": json.loads(metadata.get("citations_json", "[]")),
            "trace_id": metadata.get("trace_id", ""),
            "cached_question": metadata.get("question", ""),
            "similarity": round(similarity, 4),
        }

    def store(
        self,
        question: str,
        question_embedding: list[float],
        embedding_model: str,
        answer: str,
        citations: list[dict[str, Any]],
        trace_id: str,
    ) -> None:
        col = self._collection(embedding_model)
        col.add(
            ids=[uuid4().hex],
            embeddings=[question_embedding],
            documents=[answer],
            metadatas=[{
                "question": question,
                "citations_json": json.dumps(citations, ensure_ascii=False),
                "trace_id": trace_id,
            }],
        )

    def clear(self) -> None:
        try:
            self._client.delete_collection(COLLECTION_NAME)
            logger.info("Семантический кэш ответов очищен")
        except Exception:
            pass  # коллекции могло не быть

    def mark_dirty(self) -> None:
        """Индекс изменился → все закэшированные ответы потенциально устарели."""
        self.clear()

    def count(self) -> int:
        try:
            return self._client.get_collection(COLLECTION_NAME).count()
        except Exception:
            return 0
