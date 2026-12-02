"""LexicalIndex — лексический поиск BM25.

BM25 — классический поисковый алгоритм «по словам»: он находит чанки,
где встречаются слова запроса, и ничего не знает о смысле. Идеальная
пара к векторному поиску: BM25 попадает в точные термины (номера багов,
имена endpoint'ов), вектора — в перефразировки.

Индекс строится в памяти из таблицы chunks (SQLite — источник истины)
и перестраивается лениво после каждой индексации или удаления документа.
"""

from __future__ import annotations

import re
import threading

from loguru import logger
from rank_bm25 import BM25Okapi

from backend.app.models.db import Database


def tokenize(text: str) -> list[str]:
    """Простая токенизация: слова в нижнем регистре. Работает и для русского."""
    return re.findall(r"\w+", text.lower())


class LexicalIndex:
    """BM25-индекс по всем чанкам с ленивой перестройкой."""

    def __init__(self, db: Database):
        self.db = db
        self._lock = threading.Lock()
        self._dirty = True
        self._bm25: BM25Okapi | None = None
        # Параллельные списки: чанк i в корпусе ↔ метаданные i
        self._chunk_ids: list[str] = []
        self._chunk_meta: list[dict] = []
        self._chunk_words: list[set[str]] = []

    def mark_dirty(self) -> None:
        """Сообщить, что чанки изменились — индекс перестроится при следующем поиске."""
        with self._lock:
            self._dirty = True

    def _rebuild_if_needed(self) -> None:
        with self._lock:
            if not self._dirty:
                return
            chunks = self.db.all_chunks()
            self._chunk_ids = [c["id"] for c in chunks]
            self._chunk_meta = [
                {
                    "collection": c["collection"],
                    "source_type": c["doc_source_type"],
                    "doc_id": c["doc_id"],
                }
                for c in chunks
            ]
            corpus = [tokenize(c["text"]) for c in chunks]
            # Множества слов каждого чанка: ими проверяем, что чанк вообще
            # содержит слова запроса (BM25-score на крошечном корпусе может
            # быть отрицательным из-за сглаживания IDF — это не значит,
            # что совпадения нет)
            self._chunk_words = [set(tokens) for tokens in corpus]
            self._bm25 = BM25Okapi(corpus) if corpus else None
            self._dirty = False
            logger.info("BM25-индекс перестроен: {} чанков", len(chunks))

    def search(
        self,
        query: str,
        top_k: int,
        collection: str | None = None,
        source_type: str | None = None,
        doc_id: str | None = None,
    ) -> list[tuple[str, float]]:
        """Вернуть [(chunk_id, bm25_score)] по убыванию релевантности."""
        self._rebuild_if_needed()
        if self._bm25 is None:
            return []

        query_tokens = tokenize(query)
        scores = self._bm25.get_scores(query_tokens)
        query_words = set(query_tokens)

        results: list[tuple[str, float]] = []
        for index, score in enumerate(scores):
            if not (query_words & self._chunk_words[index]):
                continue  # ни одного слова запроса в чанке
            meta = self._chunk_meta[index]
            if collection and meta["collection"] != collection:
                continue
            if source_type and meta["source_type"] != source_type:
                continue
            if doc_id and meta["doc_id"] != doc_id:
                continue
            results.append((self._chunk_ids[index], float(score)))

        results.sort(key=lambda pair: pair[1], reverse=True)
        return results[:top_k]
