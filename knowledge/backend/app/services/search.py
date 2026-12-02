"""SearchService — три режима поиска и все «крутилки» поверх них.

Режимы:
- vector — семантический поиск по векторам (Chroma): находит перефразировки;
- bm25   — лексический поиск по словам: находит точные термины;
- hybrid — Reciprocal Rank Fusion двух списков: лучшее из обоих миров.

Дополнительно:
- MMR (Maximal Marginal Relevance) — борьба с дубликатами в выдаче:
  следующий чанк выбирается и релевантным, и непохожим на уже выбранные;
- reranker — точная дорасстановка кандидатов кросс-энкодером;
- фильтры по метаданным (коллекция, тип источника, документ);
- порог score.
"""

from __future__ import annotations

import time
from typing import Any, Protocol

import numpy as np

from backend.app.models.db import Database
from backend.app.services.lexical import LexicalIndex
from backend.app.services.vector_store import VectorStore


class Reranker(Protocol):
    def rerank(self, query: str, passages: list[str]) -> list[float]: ...


class Embedder(Protocol):
    model_name: str

    def embed_texts(self, texts: list[str], kind: str = "passage") -> list[list[float]]: ...


# ──────────────────────────────────────────────────────────────────────
# Алгоритмы (чистые функции — их проверяют unit-тесты)
# ──────────────────────────────────────────────────────────────────────


def rrf_fuse(ranked_lists: list[list[str]], k: int = 60) -> list[tuple[str, float]]:
    """Reciprocal Rank Fusion: объединить несколько ранжированных списков.

    Каждый документ получает сумму 1 / (k + позиция) по всем спискам,
    где он встретился. Документ, найденный ОБОИМИ способами, почти всегда
    обгоняет найденного только одним — в этом сила гибридного поиска.
    Константа k сглаживает вклад позиций (обычно 60).
    """
    scores: dict[str, float] = {}
    for ranked in ranked_lists:
        for position, item_id in enumerate(ranked):
            scores[item_id] = scores.get(item_id, 0.0) + 1.0 / (k + position + 1)
    return sorted(scores.items(), key=lambda pair: pair[1], reverse=True)


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    norm = float(np.linalg.norm(a) * np.linalg.norm(b))
    if norm == 0:
        return 0.0
    return float(np.dot(a, b) / norm)


def mmr_select(
    query_vector: list[float],
    candidates: list[tuple[str, list[float]]],
    mmr_lambda: float,
    select_n: int,
) -> list[str]:
    """Maximal Marginal Relevance: выбрать релевантные И разнообразные чанки.

    На каждом шаге берём кандидата с лучшим балансом:
        mmr = λ * похожесть_на_запрос − (1 − λ) * похожесть_на_уже_выбранные
    λ = 1 — чистая релевантность (как обычный поиск),
    λ = 0 — максимальное разнообразие.
    """
    if not candidates:
        return []
    query = np.array(query_vector)
    vectors = {cid: np.array(vec) for cid, vec in candidates}
    relevance = {cid: cosine_similarity(query, vec) for cid, vec in vectors.items()}

    selected: list[str] = []
    remaining = [cid for cid, _ in candidates]
    while remaining and len(selected) < select_n:
        best_id, best_score = None, -float("inf")
        for cid in remaining:
            redundancy = max(
                (cosine_similarity(vectors[cid], vectors[sel]) for sel in selected),
                default=0.0,
            )
            score = mmr_lambda * relevance[cid] - (1 - mmr_lambda) * redundancy
            if score > best_score:
                best_id, best_score = cid, score
        selected.append(best_id)
        remaining.remove(best_id)
    return selected


# ──────────────────────────────────────────────────────────────────────
# Сервис
# ──────────────────────────────────────────────────────────────────────


class SearchService:
    """Оркестратор поиска: режимы, фильтры, MMR, reranker."""

    def __init__(
        self,
        db: Database,
        vector_store: VectorStore,
        lexical: LexicalIndex,
        get_config,       # () -> AppConfig
        get_embedder,     # () -> Embedder
        get_reranker,     # () -> Reranker
    ):
        self.db = db
        self.vector_store = vector_store
        self.lexical = lexical
        self.get_config = get_config
        self.get_embedder = get_embedder
        self.get_reranker = get_reranker

    def search(
        self,
        query: str,
        mode: str = "hybrid",
        top_k: int = 5,
        threshold: float | None = None,
        collection: str | None = None,
        source_type: str | None = None,
        doc_id: str | None = None,
        use_mmr: bool = False,
        mmr_lambda: float = 0.5,
        use_reranker: bool = False,
    ) -> tuple[list[dict[str, Any]], dict[str, float]]:
        """Выполнить поиск. Возвращает (список хитов, тайминги этапов в мс)."""
        config = self.get_config()
        timings: dict[str, float] = {}

        # Сколько кандидатов достать: для MMR и реранка нужен запас,
        # из которого потом выберем top_k лучших
        candidates_n = top_k
        if use_mmr:
            candidates_n = max(candidates_n, config.retrieval.mmr_candidates)
        if use_reranker:
            candidates_n = max(candidates_n, config.retrieval.rerank_candidates)

        query_vector: list[float] | None = None

        # ── 1. Получение кандидатов выбранным режимом ────────────────
        started = time.perf_counter()
        if mode == "bm25":
            scored = self.lexical.search(
                query, candidates_n, collection, source_type, doc_id
            )
        elif mode == "vector":
            query_vector = self._embed_query(query)
            scored = self._vector_search(
                query_vector, candidates_n, collection, source_type, doc_id
            )
        else:  # hybrid
            query_vector = self._embed_query(query)
            vector_hits = self._vector_search(
                query_vector, candidates_n, collection, source_type, doc_id
            )
            bm25_hits = self.lexical.search(
                query, candidates_n, collection, source_type, doc_id
            )
            fused = rrf_fuse(
                [[cid for cid, _ in vector_hits], [cid for cid, _ in bm25_hits]],
                k=config.retrieval.rrf_k,
            )
            scored = fused[:candidates_n]
        timings["retrieval"] = (time.perf_counter() - started) * 1000

        # ── 2. Порог score ───────────────────────────────────────────
        if threshold is not None:
            scored = [(cid, s) for cid, s in scored if s >= threshold]

        # ── 3. MMR: разнообразие вместо дубликатов ───────────────────
        if use_mmr and scored:
            started = time.perf_counter()
            scored = self._apply_mmr(query, query_vector, scored, mmr_lambda, top_k)
            timings["mmr"] = (time.perf_counter() - started) * 1000

        # ── 4. Reranker: точная дорасстановка ────────────────────────
        pre_rerank_ranks: dict[str, int] = {}
        if use_reranker and scored:
            started = time.perf_counter()
            pre_rerank_ranks = {cid: i + 1 for i, (cid, _) in enumerate(scored)}
            scored = self._apply_reranker(query, scored)
            timings["rerank"] = (time.perf_counter() - started) * 1000

        scored = scored[:top_k]

        # ── 5. Гидратация: полные тексты и метаданные из SQLite ──────
        hits = self._hydrate(scored, pre_rerank_ranks)
        return hits, timings

    # ── шаги конвейера ───────────────────────────────────────────────

    def _embed_query(self, query: str) -> list[float]:
        embedder = self.get_embedder()
        return embedder.embed_texts([query], kind="query")[0]

    def _vector_search(
        self,
        query_vector: list[float],
        top_k: int,
        collection: str | None,
        source_type: str | None,
        doc_id: str | None,
    ) -> list[tuple[str, float]]:
        embedder = self.get_embedder()
        where = VectorStore.build_where(
            {"collection": collection, "source_type": source_type, "doc_id": doc_id}
        )
        raw = self.vector_store.query(
            embedder.model_name, query_vector, top_k, where
        )
        # doc2query: вопросы-спутники имеют id «chunk_id::qN» — сводим их
        # к родительскому чанку, оставляя лучший score
        best: dict[str, float] = {}
        order: list[str] = []
        for cid, score in raw:
            parent = cid.split("::")[0]
            if parent not in best:
                order.append(parent)
            if score > best.get(parent, -1.0):
                best[parent] = score
        return [(cid, best[cid]) for cid in order]

    def _apply_mmr(
        self,
        query: str,
        query_vector: list[float] | None,
        scored: list[tuple[str, float]],
        mmr_lambda: float,
        top_k: int,
    ) -> list[tuple[str, float]]:
        if query_vector is None:  # режим bm25 — вектора запроса ещё нет
            query_vector = self._embed_query(query)
        ids = [cid for cid, _ in scored]
        vectors = self.vector_store.get_embeddings(ids)
        candidates = [(cid, vectors[cid]) for cid in ids if cid in vectors]
        if not candidates:
            return scored  # векторов нет (чанки не проиндексированы) — MMR невозможен
        original_scores = dict(scored)
        selected_ids = mmr_select(query_vector, candidates, mmr_lambda, top_k)
        return [(cid, original_scores.get(cid, 0.0)) for cid in selected_ids]

    def _apply_reranker(
        self, query: str, scored: list[tuple[str, float]]
    ) -> list[tuple[str, float]]:
        ids = [cid for cid, _ in scored]
        chunks = self.db.get_chunks_by_ids(ids)
        texts = {c["id"]: c["text"] for c in chunks}
        passages = [texts.get(cid, "") for cid in ids]
        reranker = self.get_reranker()
        rerank_scores = reranker.rerank(query, passages)
        rescored = list(zip(ids, rerank_scores, strict=True))
        rescored.sort(key=lambda pair: pair[1], reverse=True)
        return rescored

    def hydrate(self, scored: list[tuple[str, float]]) -> list[dict[str, Any]]:
        """Публичная гидратация: [(chunk_id, score)] → карточки чанков.

        Используется анализом документации для фрагментов «связанного
        контекста продукта».
        """
        return self._hydrate(scored, {})

    def _hydrate(
        self, scored: list[tuple[str, float]], pre_rerank_ranks: dict[str, int]
    ) -> list[dict[str, Any]]:
        """Собрать полные карточки чанков из SQLite в порядке выдачи."""
        ids = [cid for cid, _ in scored]
        scores = dict(scored)
        chunks = self.db.get_chunks_by_ids(ids)
        docs: dict[str, dict] = {}
        hits = []
        for rank, chunk in enumerate(chunks, start=1):
            doc = docs.get(chunk["doc_id"])
            if doc is None:
                doc = self.db.get_document(chunk["doc_id"]) or {}
                docs[chunk["doc_id"]] = doc
            hits.append(
                {
                    "chunk_id": chunk["id"],
                    "doc_id": chunk["doc_id"],
                    "filename": doc.get("filename", "?"),
                    # Путь документа относительно каталога, из которого его
                    # загрузили (knowledge ingest сохраняет подкаталоги)
                    "source_path": doc.get("filename", "?"),
                    "collection": doc.get("collection", "?"),
                    "source_type": doc.get("source_type", "generic"),
                    "page": chunk["page"],
                    "heading_path": chunk["heading_path"],
                    "issue_key": chunk["issue_key"],
                    "path": chunk["path"],
                    "text": chunk["text"],
                    "score": round(scores.get(chunk["id"], 0.0), 6),
                    "rank": rank,
                    "pre_rerank_rank": pre_rerank_ranks.get(chunk["id"]),
                }
            )
        return hits
