"""Тесты конвейера чата на FakeLLM и FakeEmbedder."""

import pytest

from backend.app.core.constants import NOT_FOUND_PHRASE
from backend.app.core.settings import AppConfig, AppPaths
from backend.app.models.db import Database
from backend.app.services.chat import ChatService, build_context, extract_citations
from backend.app.services.chunking import ChunkService
from backend.app.services.documents import DocumentService
from backend.app.services.fakes import FakeEmbedder, FakeLLM
from backend.app.services.history import HistoryService
from backend.app.services.ingestion import IngestionService
from backend.app.services.lexical import LexicalIndex
from backend.app.services.loaders.registry import LoaderRegistry
from backend.app.services.search import SearchService
from backend.app.services.trace import TraceService
from backend.app.services.vector_store import VectorStore
from tests.test_ingestion import wait_for_task

# ── unit: сборка контекста и citations ───────────────────────────────


def make_hit(number: int, text: str = "текст") -> dict:
    return {
        "chunk_id": f"d:{number}", "doc_id": "d", "filename": "f.md",
        "collection": "default", "source_type": "generic", "page": number,
        "heading_path": None, "issue_key": None, "path": None,
        "text": text, "score": 0.9, "rank": number, "pre_rerank_rank": None,
    }


def test_build_context_numbers_fragments():
    context, used = build_context([make_hit(1, "первый"), make_hit(2, "второй")], 10000)
    assert "[1] Источник: f.md, стр. 1" in context
    assert "[2]" in context
    assert len(used) == 2


def test_build_context_respects_budget():
    hits = [make_hit(i, "оченьдлинныйтекст " * 50) for i in range(1, 6)]
    context, used = build_context(hits, budget_chars=2000)
    assert len(used) < 5
    assert len(used) >= 1  # хотя бы один фрагмент всегда включается


def test_extract_citations_maps_numbers_to_chunks():
    hits = [make_hit(1), make_hit(2), make_hit(3)]
    citations = extract_citations("Ответ по данным [1] и [3].", hits)
    assert [c["number"] for c in citations] == [1, 3]
    assert citations[0]["chunk_id"] == "d:1"


def test_extract_citations_ignores_out_of_range():
    citations = extract_citations("Смотри [7].", [make_hit(1)])
    assert citations == []


# ── интеграция: полный конвейер ──────────────────────────────────────


@pytest.fixture
def chat_env(tmp_path):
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
    config.llm.provider = "fake"
    embedder = FakeEmbedder()
    llm = FakeLLM()
    lexical = LexicalIndex(db)
    ingestion = IngestionService(
        db=db, vector_store=store, chunker=ChunkService(), registry=registry,
        get_config=lambda: config, get_embedder=lambda: embedder, lexical=lexical,
    )
    search = SearchService(
        db=db, vector_store=store, lexical=lexical,
        get_config=lambda: config, get_embedder=lambda: embedder,
        get_reranker=lambda: None,
    )
    traces = TraceService(db)
    history = HistoryService(db)
    chat = ChatService(
        search=search, trace_service=traces, history=history,
        get_llm=lambda: llm, get_config=lambda: config,
    )

    uploads = documents.save_uploads(
        [("payments.md",
          "Оплата заказа выполняется банковской картой через шлюз PayFlow. "
          "Возврат средств занимает пять рабочих дней.".encode())]
    )
    wait_for_task(ingestion, ingestion.start([uploads["documents"][0]["id"]]))

    yield {"chat": chat, "db": db, "traces": traces, "history": history, "llm": llm}
    db.close()


async def collect_events(chat: ChatService, **kwargs) -> dict:
    """Прогнать ask() и разобрать события по типам."""
    events: dict[str, list] = {}
    async for event in chat.ask(**kwargs):
        events.setdefault(event["type"], []).append(event)
    return events


async def test_ask_returns_answer_with_citations(chat_env):
    events = await collect_events(
        chat_env["chat"], question="Как выполняется оплата заказа?"
    )
    assert "error" not in events
    answer = "".join(e["text"] for e in events["token"])
    assert "[1]" in answer  # FakeLLM цитирует найденный фрагмент
    citations = events["citations"][0]["citations"]
    assert citations and citations[0]["filename"] == "payments.md"
    assert events["done"][0]["trace_id"]


async def test_ask_honest_refusal_when_nothing_found(chat_env):
    events = await collect_events(
        chat_env["chat"], question="Какая столица Австралии?"
    )
    answer = "".join(e["text"] for e in events["token"]).strip()
    assert answer == NOT_FOUND_PHRASE
    assert events["citations"][0]["citations"] == []


async def test_trace_contains_full_pipeline(chat_env):
    events = await collect_events(chat_env["chat"], question="Сколько занимает возврат средств?")
    trace_id = events["done"][0]["trace_id"]
    trace = chat_env["traces"].get(trace_id)
    stage_names = [s["name"] for s in trace["stages"]]
    assert "Поиск фрагментов" in stage_names
    assert "Генерация ответа" in stage_names
    assert trace["final_prompt"] and "Вопрос:" in trace["final_prompt"]
    assert trace["chunks"]  # найденные чанки записаны
    assert trace["usage"]["prompt_tokens"] > 0


async def test_history_saved_and_used_for_rewriting(chat_env):
    chat = chat_env["chat"]
    await collect_events(chat, question="Что такое PayFlow?", session_id="s1")
    messages = chat_env["history"].get_messages("s1")
    assert len(messages) == 2  # вопрос + ответ

    events = await collect_events(
        chat, question="А сколько занимает возврат?", session_id="s1", use_history=True
    )
    trace = chat_env["traces"].get(events["done"][0]["trace_id"])
    # FakeLLM возвращает вопрос без изменений — но этап переписывания был
    assert trace["rewritten_query"] is not None
    assert any(s["name"] == "Переписывание вопроса" for s in trace["stages"])


async def test_compare_no_rag_produces_second_answer(chat_env):
    events = await collect_events(
        chat_env["chat"], question="Как выполняется оплата заказа?", compare_no_rag=True
    )
    assert "answer_no_rag" in events
    no_rag = events["answer_no_rag"][0]["text"]
    # Без контекста FakeLLM не находит фрагментов → честный отказ;
    # в реальности тут был бы ответ «из головы» модели
    assert no_rag  # ответ без RAG получен и отличается от основного
    main_answer = "".join(e["text"] for e in events["token"])
    assert no_rag != main_answer


async def test_no_rag_mode_skips_retrieval_entirely(chat_env):
    """Режим «без RAG»: вопрос уходит модели напрямую, без поиска."""
    events = await collect_events(
        chat_env["chat"], question="Как выполняется оплата заказа?", no_rag=True
    )
    assert "error" not in events
    answer = "".join(e["text"] for e in events["token"])
    assert "без документов" in answer  # FakeLLM отвечает «из головы»
    assert events["citations"][0]["citations"] == []  # источников нет
    assert events["done"][0]["no_rag"] is True

    trace = chat_env["traces"].get(events["done"][0]["trace_id"])
    assert trace["params"]["no_rag"] is True
    assert trace["chunks"] == []  # retrieval не выполнялся
    assert "Фрагменты" not in trace["final_prompt"]  # документов в промпте нет


async def test_usage_event_present(chat_env):
    events = await collect_events(chat_env["chat"], question="оплата")
    assert events["usage"][0]["prompt_tokens"] > 0
