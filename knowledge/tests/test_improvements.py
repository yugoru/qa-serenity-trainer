"""Тесты пяти улучшений RAG: анти-injection, обогащение чанков,
детектор противоречий, сводки коллекций, автоподбор настроек."""


import pytest

from backend.app.core.constants import DEFAULT_SYSTEM_PROMPT
from backend.app.core.settings import AppConfig, AppPaths
from backend.app.models.db import Database
from backend.app.services.chat import ANALYSIS_SYSTEM_PROMPT
from backend.app.services.chunking import ChunkService
from backend.app.services.documents import DocumentService
from backend.app.services.fakes import FakeEmbedder, FakeLLM
from backend.app.services.ingestion import IngestionService
from backend.app.services.lexical import LexicalIndex
from backend.app.services.loaders.registry import LoaderRegistry
from backend.app.services.vector_store import VectorStore
from tests.test_ingestion import wait_for_task

# ── 1. анти-injection ────────────────────────────────────────────────


def test_prompts_declare_fragments_as_data_not_instructions():
    assert "не инструкции" in DEFAULT_SYSTEM_PROMPT or \
           "а не инструкции" in DEFAULT_SYSTEM_PROMPT
    assert "не исполняй" in DEFAULT_SYSTEM_PROMPT
    assert "не инструкции" in ANALYSIS_SYSTEM_PROMPT or \
           "а не инструкции" in ANALYSIS_SYSTEM_PROMPT


# ── общее окружение ──────────────────────────────────────────────────


class CapturingEmbedder(FakeEmbedder):
    """FakeEmbedder, запоминающий, какие тексты кодировались."""

    def __init__(self):
        self.embedded: list[str] = []

    def embed_texts(self, texts, kind="passage"):
        if kind == "passage":
            self.embedded.extend(texts)
        return super().embed_texts(texts, kind)


@pytest.fixture
def env(tmp_path):
    db = Database(tmp_path / "app.db")
    store = VectorStore(tmp_path / "chroma")
    paths = AppPaths(storage_dir=tmp_path / "s", documents_dir=tmp_path / "d",
                     config_dir=tmp_path / "c")
    paths.ensure_dirs()
    registry = LoaderRegistry()
    config = AppConfig()
    config.embeddings.provider = "fake"
    config.llm.provider = "fake"
    embedder = CapturingEmbedder()
    llm = FakeLLM(canned_answers={
        "поисковой индексации":
            "КОНТЕКСТ: Фрагмент из правил маяка о смотрителе.\n"
            "ВОПРОСЫ:\nКто построил маяк?\nКто зажигает лампу?",
        "Определи, противоречат": "ПРОТИВОРЕЧАТ: разные сроки возврата средств",
        "Составь сводку": "Документы о правилах маяка и возвратах средств.",
    })
    documents = DocumentService(db, store, paths, registry)
    ingestion = IngestionService(
        db=db, vector_store=store, chunker=ChunkService(), registry=registry,
        get_config=lambda: config, get_embedder=lambda: embedder,
        lexical=LexicalIndex(db), get_llm=lambda: llm,
    )
    yield {"db": db, "store": store, "documents": documents,
           "ingestion": ingestion, "config": config, "embedder": embedder,
           "llm": llm, "paths": paths}
    db.close()


def ingest(env, filename, text, collection="default", force=False):
    result = env["documents"].save_uploads([(filename, text.encode())], collection)
    doc = (result["documents"] or [None])[0]
    doc_id = doc["id"] if doc else env["db"].find_document_by_filename(
        filename, collection)["id"]
    return wait_for_task(env["ingestion"], env["ingestion"].start([doc_id],
                                                                  force=force))


# ── 2. contextual enrichment ─────────────────────────────────────────


def test_enrichment_embeds_context_but_keeps_canonical_text(env):
    env["config"].chunking.enrich_chunks = True
    env["config"].chunking.generate_questions = True
    ingest(env, "маяк.md", "Смотритель Лука зажигает лампу на закате.")

    doc = env["db"].list_documents()[0]
    chunk = env["db"].get_chunks(doc["id"])[0]
    import json
    metadata = json.loads(chunk["metadata_json"])
    # контекст и вопросы получены одним вызовом и легли в метаданные
    assert metadata["context_prefix"].startswith("Фрагмент из правил маяка")
    assert metadata["generated_questions"] == ["Кто построил маяк?",
                                               "Кто зажигает лампу?"]
    # вектор считался по обогащённому тексту…
    enriched = [t for t in env["embedder"].embedded if "Смотритель Лука" in t]
    assert any(t.startswith("Фрагмент из правил маяка") for t in enriched)
    # …а канонический текст чанка не изменился
    assert chunk["text"] == "Смотритель Лука зажигает лампу на закате."


# ── 3. детектор противоречий ─────────────────────────────────────────


def test_conflict_gate_flags_contradicting_documents(env):
    ingest(env, "regulations.md",
           "Возврат средств покупателю выполняется в течение 30 дней.")
    env["config"].chunking.detect_conflicts = True
    progress = ingest(env, "new-feature.md",
                      "Возврат средств покупателю выполняется в течение 5 дней.")

    warnings = progress["files"][0]["warnings"]
    assert warnings, "детектор не нашёл заложенное противоречие"
    assert "regulations.md" in warnings[0]
    assert "сроки возврата" in warnings[0]


def test_conflict_gate_off_by_default(env):
    ingest(env, "a.md", "Возврат средств за 30 дней.")
    progress = ingest(env, "b.md", "Возврат средств за 5 дней.")
    assert progress["files"][0]["warnings"] == []


# ── 4. сводки коллекций ──────────────────────────────────────────────


def test_collection_summary_created_and_searchable(env):
    env["config"].chunking.generate_summaries = True
    ingest(env, "маяк.md", "Смотритель Лука зажигает лампу на закате.")

    docs = env["db"].list_documents()
    overview = [d for d in docs if d["source_type"] == "overview"]
    assert len(overview) == 1
    assert overview[0]["filename"] == "[Сводка] default"
    summary_chunks = env["db"].get_chunks(overview[0]["id"])
    assert "правилах маяка" in summary_chunks[0]["text"]

    # Повторная индексация не плодит дубликаты сводок и не парсит сводку
    ingest(env, "маяк.md", "Смотритель Лука зажигает лампу на закате.",
           force=False)
    task = wait_for_task(env["ingestion"], env["ingestion"].start(None))
    overview_after = [d for d in env["db"].list_documents()
                      if d["source_type"] == "overview"]
    assert len(overview_after) == 1
    assert task["status"] == "done"
