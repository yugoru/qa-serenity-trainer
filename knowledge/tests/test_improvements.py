"""Тесты пяти улучшений RAG: анти-injection, обогащение чанков,
детектор противоречий, сводки коллекций, автоподбор настроек."""

import time

import pytest
import yaml

from backend.app.core.constants import DEFAULT_SYSTEM_PROMPT
from backend.app.core.settings import AppConfig, AppPaths, Secrets
from backend.app.models.db import Database
from backend.app.services.autotune import AutotuneService, score_of
from backend.app.services.chat import ANALYSIS_SYSTEM_PROMPT, ChatService
from backend.app.services.chunking import ChunkService
from backend.app.services.documents import DocumentService
from backend.app.services.eval import EvalService
from backend.app.services.fakes import FakeEmbedder, FakeLLM
from backend.app.services.history import HistoryService
from backend.app.services.ingestion import IngestionService
from backend.app.services.lexical import LexicalIndex
from backend.app.services.loaders.registry import LoaderRegistry
from backend.app.services.search import SearchService
from backend.app.services.settings_service import SettingsService
from backend.app.services.trace import TraceService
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


# ── 5. автоподбор настроек ───────────────────────────────────────────


def make_autotune_env(env, tmp_path):
    settings = SettingsService(env["paths"], Secrets(_env_file=None), env["db"])
    settings._config = env["config"]  # общий конфиг с ingestion
    search = SearchService(
        db=env["db"], vector_store=env["store"], lexical=LexicalIndex(env["db"]),
        get_config=lambda: env["config"], get_embedder=lambda: env["embedder"],
        get_reranker=lambda: None,
    )
    chat = ChatService(
        search=search, trace_service=TraceService(env["db"]),
        history=HistoryService(env["db"]),
        get_llm=lambda: env["llm"], get_config=lambda: env["config"],
    )
    datasets = tmp_path / "eval-data"
    datasets.mkdir()
    (datasets / "mini.yaml").write_text(yaml.safe_dump({"cases": [
        {"id": "1", "question": "Кто зажигает лампу на закате?",
         "expected_keywords": ["Лука"]},
        {"id": "2", "question": "Какова масса Юпитера?", "must_refuse": True},
    ]}, allow_unicode=True), encoding="utf-8")
    eval_service = EvalService(
        chat=chat, search=search, db=env["db"],
        get_config=lambda: env["config"], datasets_dir=datasets,
    )
    return AutotuneService(
        settings_service=settings, ingestion=env["ingestion"],
        eval_service=eval_service, db=env["db"],
        search_space=[
            ("top_k", "retrieval", [3, 8]),
            ("chunk_size", "chunking", [300]),  # проверяет ветку с переиндексацией
        ],
    )


def test_autotune_loop_runs_experiments_and_keeps_valid_profile(env, tmp_path):
    ingest(env, "маяк.md", "Смотритель Лука зажигает лампу на закате.")
    autotune = make_autotune_env(env, tmp_path)

    task_id = autotune.start("mini", None, max_experiments=4)
    deadline = time.time() + 60
    while time.time() < deadline:
        progress = autotune.progress(task_id)
        if progress["status"] in ("done", "error"):
            break
        time.sleep(0.2)

    assert progress["status"] == "done", progress
    assert progress["baseline_score"] is not None
    assert progress["best_score"] >= progress["baseline_score"]
    # Эксперименты записаны с решениями keep/discard
    assert progress["experiments"]
    assert all(e["score"] is not None or e["error"] for e in progress["experiments"])
    # Итоговый профиль валиден и сохранён
    assert progress["best_config"]["retrieval"]["top_k"] in (3, 5, 8)
    # История прогонов легла в eval_runs (базовый + эксперименты)
    assert len(env["db"].list_eval_runs()) >= 2


def test_score_function_prefers_passed_rate():
    low = score_of({"passed_rate": 0.5, "retrieval_hit_rate": 1.0,
                    "keyword_coverage_avg": 1.0})
    high = score_of({"passed_rate": 0.9, "retrieval_hit_rate": 0.5,
                     "keyword_coverage_avg": 0.5})
    assert high > low
