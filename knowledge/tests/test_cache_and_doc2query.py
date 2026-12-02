"""Тесты семантического кэша ответов и doc2query."""

import pytest

from backend.app.core.settings import AppConfig, AppPaths
from backend.app.models.db import Database
from backend.app.services.chat import ChatService
from backend.app.services.chunking import ChunkService
from backend.app.services.documents import DocumentService
from backend.app.services.fakes import FakeEmbedder, FakeLLM
from backend.app.services.history import HistoryService
from backend.app.services.ingestion import IngestionService
from backend.app.services.lexical import LexicalIndex
from backend.app.services.loaders.registry import LoaderRegistry
from backend.app.services.search import SearchService
from backend.app.services.semantic_cache import SemanticCache
from backend.app.services.trace import TraceService
from backend.app.services.vector_store import VectorStore
from tests.test_ingestion import wait_for_task

# ── unit: SemanticCache ──────────────────────────────────────────────


def test_cache_store_and_lookup(tmp_path):
    cache = SemanticCache(tmp_path / "qa_cache")
    embedding = FakeEmbedder().embed_texts(["кто построил маяк"])[0]
    cache.store("кто построил маяк", embedding, "fake-hash-embedder",
                "Фаддей [1]", [{"number": 1}], "trace-1")

    hit = cache.lookup(embedding, "fake-hash-embedder", threshold=0.97)
    assert hit is not None
    assert hit["answer"] == "Фаддей [1]"
    assert hit["citations"] == [{"number": 1}]
    assert hit["similarity"] >= 0.97


def test_cache_miss_below_threshold(tmp_path):
    cache = SemanticCache(tmp_path / "qa_cache")
    embedder = FakeEmbedder()
    cache.store("кто построил маяк",
                embedder.embed_texts(["кто построил маяк"])[0],
                "m", "ответ", [], "t")
    other = embedder.embed_texts(["сколько стоит доставка заказа"])[0]
    assert cache.lookup(other, "m", threshold=0.97) is None


def test_cache_reset_on_model_change(tmp_path):
    cache = SemanticCache(tmp_path / "qa_cache")
    embedding = FakeEmbedder().embed_texts(["вопрос"])[0]
    cache.store("вопрос", embedding, "model-a", "ответ", [], "t")
    assert cache.count() == 1
    # Обращение с другой моделью просто сбрасывает кэш — без ошибок
    assert cache.lookup(embedding, "model-b") is None
    assert cache.count() == 0


# ── интеграция: кэш в конвейере чата ─────────────────────────────────


@pytest.fixture
def chat_env(tmp_path):
    db = Database(tmp_path / "app.db")
    store = VectorStore(tmp_path / "chroma")
    cache = SemanticCache(tmp_path / "qa_cache")
    paths = AppPaths(storage_dir=tmp_path / "s", documents_dir=tmp_path / "d",
                     config_dir=tmp_path / "c")
    paths.ensure_dirs()
    registry = LoaderRegistry()
    config = AppConfig()
    config.embeddings.provider = "fake"
    config.llm.provider = "fake"
    embedder = FakeEmbedder()
    llm = FakeLLM(canned_answers={
        "сформулируй": "Кто построил маяк?\nЧто стоит на берегу?",
    })
    lexical = LexicalIndex(db)

    class Notifier:
        def mark_dirty(self):
            lexical.mark_dirty()
            cache.clear()

    documents = DocumentService(db, store, paths, registry,
                                on_index_change=Notifier().mark_dirty)
    ingestion = IngestionService(
        db=db, vector_store=store, chunker=ChunkService(), registry=registry,
        get_config=lambda: config, get_embedder=lambda: embedder,
        lexical=Notifier(), get_llm=lambda: llm,
    )
    search = SearchService(db=db, vector_store=store, lexical=lexical,
                           get_config=lambda: config,
                           get_embedder=lambda: embedder,
                           get_reranker=lambda: None)
    chat = ChatService(
        search=search, trace_service=TraceService(db), history=HistoryService(db),
        get_llm=lambda: llm, get_config=lambda: config,
        cache=cache, get_embedder=lambda: embedder,
    )
    uploads = documents.save_uploads([(
        "lighthouse.md",
        "Маяк на скалистом берегу построил инженер Фаддей в старые времена.".encode(),
    )])
    wait_for_task(ingestion, ingestion.start([uploads["documents"][0]["id"]]))
    yield {"chat": chat, "llm": llm, "cache": cache, "config": config,
           "documents": documents, "ingestion": ingestion, "db": db,
           "store": store, "uploads": uploads}
    db.close()


async def run_ask(chat, **kwargs):
    events = {}
    async for e in chat.ask(**kwargs):
        events.setdefault(e["type"], []).append(e)
    return events


async def test_second_identical_question_served_from_cache(chat_env):
    chat, llm = chat_env["chat"], chat_env["llm"]
    first = await run_ask(chat, question="Кто построил маяк?", use_cache=True)
    assert first["done"][0]["cached"] is False
    calls_after_first = len(llm.calls)

    second = await run_ask(chat, question="Кто построил маяк?", use_cache=True)
    assert second["done"][0]["cached"] is True
    assert len(llm.calls) == calls_after_first  # LLM не вызывалась
    # Ответ и citations совпадают с первым прогоном
    assert second["done"][0]["answer"] == first["done"][0]["answer"]


async def test_cache_disabled_by_default(chat_env):
    chat, llm = chat_env["chat"], chat_env["llm"]
    await run_ask(chat, question="Кто построил маяк?")
    calls = len(llm.calls)
    second = await run_ask(chat, question="Кто построил маяк?")
    assert second["done"][0]["cached"] is False
    assert len(llm.calls) > calls  # без кэша LLM вызывается каждый раз


async def test_reindex_clears_cache(chat_env):
    chat = chat_env["chat"]
    await run_ask(chat, question="Кто построил маяк?", use_cache=True)
    assert chat_env["cache"].count() == 1

    doc_id = chat_env["uploads"]["documents"][0]["id"]
    wait_for_task(chat_env["ingestion"],
                  chat_env["ingestion"].start([doc_id], force=True))
    assert chat_env["cache"].count() == 0  # индекс изменился → кэш пуст


# ── doc2query ────────────────────────────────────────────────────────


async def test_doc2query_indexes_questions_and_search_translates_ids(chat_env):
    config = chat_env["config"]
    config.chunking.generate_questions = True
    doc_id = chat_env["uploads"]["documents"][0]["id"]

    wait_for_task(chat_env["ingestion"],
                  chat_env["ingestion"].start([doc_id], force=True))

    # Вопросы легли в метаданные чанка (прозрачность)
    import json
    chunks = chat_env["db"].get_chunks(doc_id)
    metadata = json.loads(chunks[0]["metadata_json"])
    assert metadata["generated_questions"] == ["Кто построил маяк?",
                                               "Что стоит на берегу?"]

    # В Chroma больше записей, чем чанков (вопросы-спутники)
    assert chat_env["store"].count() > len(chunks)

    # Поиск возвращает родительские чанки, без "::q" в id и без дублей
    events = await run_ask(chat_env["chat"], question="Кто построил маяк?")
    assert events["citations"][0]["citations"]
    hits = events["citations"][0]["citations"]
    assert all("::" not in c["chunk_id"] for c in hits)
    assert len({c["chunk_id"] for c in hits}) == len(hits)
