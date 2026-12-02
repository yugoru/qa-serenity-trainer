"""Тесты поиска: RRF, MMR, режимы, фильтры, reranker."""

import pytest

from backend.app.core.settings import AppConfig, AppPaths
from backend.app.models.db import Database
from backend.app.services.chunking import ChunkService
from backend.app.services.documents import DocumentService
from backend.app.services.fakes import FakeEmbedder
from backend.app.services.ingestion import IngestionService
from backend.app.services.lexical import LexicalIndex
from backend.app.services.loaders.registry import LoaderRegistry
from backend.app.services.search import SearchService, mmr_select, rrf_fuse
from backend.app.services.vector_store import VectorStore
from tests.test_ingestion import wait_for_task

# ── unit: RRF ────────────────────────────────────────────────────────


def test_rrf_document_in_both_lists_wins():
    vector_list = ["a", "b", "c"]
    bm25_list = ["d", "b", "e"]
    fused = rrf_fuse([vector_list, bm25_list], k=60)
    # "b" встречается в обоих списках → суммарный score выше всех
    assert fused[0][0] == "b"


def test_rrf_respects_positions():
    fused = rrf_fuse([["a", "b"], ["a", "b"]], k=60)
    assert [cid for cid, _ in fused] == ["a", "b"]
    assert fused[0][1] > fused[1][1]


def test_rrf_empty_lists():
    assert rrf_fuse([[], []]) == []


# ── unit: MMR ────────────────────────────────────────────────────────


def test_mmr_prefers_diverse_over_duplicate():
    query = [1.0, 0.0]
    candidates = [
        ("relevant", [1.0, 0.0]),
        ("duplicate", [0.99, 0.01]),   # почти копия первого
        ("different", [0.5, 0.5]),     # менее релевантный, но другой
    ]
    # При небольшой lambda разнообразие важнее — «different» обгоняет дубликат
    selected = mmr_select(query, candidates, mmr_lambda=0.3, select_n=2)
    assert selected == ["relevant", "different"]


def test_mmr_with_lambda_one_is_pure_relevance():
    query = [1.0, 0.0]
    candidates = [
        ("best", [1.0, 0.0]),
        ("near", [0.9, 0.1]),
        ("far", [0.0, 1.0]),
    ]
    selected = mmr_select(query, candidates, mmr_lambda=1.0, select_n=3)
    assert selected == ["best", "near", "far"]


# ── интеграция: полный поиск на FakeEmbedder ─────────────────────────


class FakeReranker:
    """Реранкер для тестов: чем короче текст, тем выше score."""

    def rerank(self, query: str, passages: list[str]) -> list[float]:
        return [-float(len(p)) for p in passages]


@pytest.fixture
def search_env(tmp_path):
    db = Database(tmp_path / "app.db")
    store = VectorStore(tmp_path / "chroma")
    paths = AppPaths(
        storage_dir=tmp_path / "storage",
        documents_dir=tmp_path / "documents",
        config_dir=tmp_path / "config",
    )
    paths.ensure_dirs()
    registry = LoaderRegistry()
    documents = DocumentService(db, store, paths, registry)
    config = AppConfig()
    config.embeddings.provider = "fake"
    embedder = FakeEmbedder()
    lexical = LexicalIndex(db)
    ingestion = IngestionService(
        db=db, vector_store=store, chunker=ChunkService(), registry=registry,
        get_config=lambda: config, get_embedder=lambda: embedder, lexical=lexical,
    )
    search = SearchService(
        db=db, vector_store=store, lexical=lexical,
        get_config=lambda: config,
        get_embedder=lambda: embedder,
        get_reranker=lambda: FakeReranker(),
    )

    # Три документа с разными темами в двух коллекциях
    uploads = documents.save_uploads(
        [
            ("payments.md", "Оплата заказа происходит картой Visa или Mastercard. "
                            "Ошибка PAY-500 возникает при таймауте банка.".encode()),
            ("delivery.md", "Доставка занимает три рабочих дня. "
                            "Курьер привозит заказ по адресу клиента.".encode()),
        ],
        collection="shop",
    )
    uploads2 = documents.save_uploads(
        [("cats.md", "Коты спят большую часть дня и любят коробки.".encode())],
        collection="poems",
    )
    all_ids = [d["id"] for d in uploads["documents"] + uploads2["documents"]]
    wait_for_task(ingestion, ingestion.start(all_ids))

    yield {"search": search, "db": db, "config": config}
    db.close()


def test_bm25_finds_exact_term(search_env):
    hits, timings = search_env["search"].search("PAY-500", mode="bm25", top_k=3)
    assert hits
    assert "PAY-500" in hits[0]["text"]
    assert "retrieval" in timings


def test_vector_mode_returns_results(search_env):
    hits, _ = search_env["search"].search("оплата картой", mode="vector", top_k=3)
    assert hits
    assert hits[0]["filename"] == "payments.md"


def test_hybrid_fuses_both_signals(search_env):
    hits, _ = search_env["search"].search("оплата заказа", mode="hybrid", top_k=5)
    assert hits
    # документ с точными словами запроса должен быть первым
    assert hits[0]["filename"] == "payments.md"
    assert [h["rank"] for h in hits] == list(range(1, len(hits) + 1))


def test_collection_filter(search_env):
    hits, _ = search_env["search"].search(
        "заказ", mode="bm25", top_k=10, collection="shop"
    )
    assert hits
    assert all(h["collection"] == "shop" for h in hits)

    hits_poems, _ = search_env["search"].search(
        "коты", mode="hybrid", top_k=10, collection="poems"
    )
    assert all(h["collection"] == "poems" for h in hits_poems)


def test_threshold_cuts_low_scores(search_env):
    hits_all, _ = search_env["search"].search("оплата картой", mode="vector", top_k=10)
    top_score = hits_all[0]["score"]
    hits_cut, _ = search_env["search"].search(
        "оплата картой", mode="vector", top_k=10, threshold=top_score + 0.01
    )
    assert len(hits_cut) < len(hits_all)


def test_reranker_reorders_and_keeps_pre_rank(search_env):
    hits, timings = search_env["search"].search(
        "заказ доставка оплата", mode="bm25", top_k=5, use_reranker=True
    )
    assert "rerank" in timings
    assert all(h["pre_rerank_rank"] is not None for h in hits)
    # FakeReranker сортирует по длине текста — самый короткий чанк первый
    lengths = [len(h["text"]) for h in hits]
    assert lengths == sorted(lengths)


def test_mmr_runs_in_vector_mode(search_env):
    hits, timings = search_env["search"].search(
        "заказ", mode="vector", top_k=3, use_mmr=True, mmr_lambda=0.5
    )
    assert hits
    assert "mmr" in timings


def test_empty_index_returns_empty(tmp_path):
    db = Database(tmp_path / "empty.db")
    store = VectorStore(tmp_path / "chroma")
    config = AppConfig()
    config.embeddings.provider = "fake"
    search = SearchService(
        db=db, vector_store=store, lexical=LexicalIndex(db),
        get_config=lambda: config,
        get_embedder=lambda: FakeEmbedder(),
        get_reranker=lambda: FakeReranker(),
    )
    hits, _ = search.search("что угодно", mode="hybrid", top_k=5)
    assert hits == []
    db.close()
