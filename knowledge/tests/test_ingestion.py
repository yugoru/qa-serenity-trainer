"""Тесты DocumentService (дедуп, zip) и IngestionService (инкрементальность)."""

import time

import pytest

from backend.app.core.settings import AppConfig, AppPaths
from backend.app.models.db import Database
from backend.app.services.chunking import ChunkService
from backend.app.services.documents import DocumentService
from backend.app.services.fakes import FakeEmbedder
from backend.app.services.ingestion import IngestionService
from backend.app.services.loaders.registry import LoaderRegistry
from backend.app.services.vector_store import VectorStore
from tests.test_loaders import make_repo_zip


class CountingEmbedder(FakeEmbedder):
    """FakeEmbedder, считающий, сколько текстов было закодировано."""

    def __init__(self):
        self.embedded_texts = 0

    def embed_texts(self, texts, kind="passage"):
        self.embedded_texts += len(texts)
        return super().embed_texts(texts, kind)


@pytest.fixture
def env(tmp_path):
    """Собранное окружение: БД, Chroma, сервисы, конфиг."""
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
    embedder = CountingEmbedder()
    ingestion = IngestionService(
        db=db,
        vector_store=store,
        chunker=ChunkService(),
        registry=registry,
        get_config=lambda: config,
        get_embedder=lambda: embedder,
    )
    yield {
        "db": db, "store": store, "documents": documents,
        "ingestion": ingestion, "config": config, "embedder": embedder,
    }
    db.close()


def wait_for_task(ingestion: IngestionService, task_id: str, timeout: float = 30.0) -> dict:
    """Дождаться завершения фоновой индексации."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        progress = ingestion.progress(task_id)
        if progress["status"] in ("done", "error"):
            return progress
        time.sleep(0.05)
    raise TimeoutError("Индексация не завершилась за отведённое время")


SAMPLE_MD = (
    "# О котах\nКоты спят большую часть дня.\n\n"
    "# О собаках\nСобаки радуются прогулкам в любую погоду.\n"
).encode()


# ── DocumentService ──────────────────────────────────────────────────


def test_upload_same_file_twice_is_deduplicated(env):
    docs = env["documents"]
    first = docs.save_uploads([("cats.md", SAMPLE_MD)])
    second = docs.save_uploads([("cats.md", SAMPLE_MD)])
    assert len(first["documents"]) == 1
    assert second["documents"] == []
    assert second["updated"] == ["cats.md"]
    assert len(docs.list_documents()) == 1


def test_upload_changed_file_updates_not_duplicates(env):
    docs = env["documents"]
    docs.save_uploads([("cats.md", SAMPLE_MD)])
    changed = SAMPLE_MD + "\nНовый абзац.".encode()
    result = docs.save_uploads([("cats.md", changed)])
    assert result["updated"] == ["cats.md"]
    all_docs = docs.list_documents()
    assert len(all_docs) == 1
    assert all_docs[0]["status"] == "uploaded"  # ждёт переиндексации


def test_zip_expansion_with_whitelist(env):
    docs = env["documents"]
    result = docs.save_uploads([("repo.zip", make_repo_zip())])
    names = sorted(d["filename"] for d in result["documents"])
    # .git, node_modules и .exe отфильтрованы
    assert names == ["repo/README.md", "repo/src/main.py"]
    by_name = {d["filename"]: d for d in result["documents"]}
    assert by_name["repo/src/main.py"]["source_type"] == "code"
    assert by_name["repo/README.md"]["source_type"] == "generic"


def test_unsupported_extension_reports_error_not_crash(env):
    result = env["documents"].save_uploads([("virus.exe", b"MZ"), ("ok.md", SAMPLE_MD)])
    assert len(result["errors"]) == 1
    assert result["errors"][0]["filename"] == "virus.exe"
    assert len(result["documents"]) == 1  # второй файл сохранился


def test_delete_document_removes_everything(env):
    docs, db, store = env["documents"], env["db"], env["store"]
    result = docs.save_uploads([("cats.md", SAMPLE_MD)])
    doc_id = result["documents"][0]["id"]
    task_id = env["ingestion"].start([doc_id])
    wait_for_task(env["ingestion"], task_id)
    assert store.count() > 0

    docs.delete_document(doc_id)
    assert db.get_chunks(doc_id) == []
    assert store.count() == 0


# ── IngestionService ─────────────────────────────────────────────────


def test_full_ingestion_pipeline(env):
    result = env["documents"].save_uploads([("cats.md", SAMPLE_MD)])
    doc_id = result["documents"][0]["id"]

    task_id = env["ingestion"].start([doc_id])
    progress = wait_for_task(env["ingestion"], task_id)

    assert progress["status"] == "done"
    assert progress["files"][0]["status"] == "done"
    doc = env["db"].get_document(doc_id)
    assert doc["status"] == "indexed"
    chunks = env["db"].get_chunks(doc_id)
    assert len(chunks) >= 2  # два раздела markdown
    assert chunks[0]["heading_path"] == "О котах"
    assert env["store"].count() == len(chunks)


def test_reindex_without_changes_skips_embedding(env):
    result = env["documents"].save_uploads([("cats.md", SAMPLE_MD)])
    doc_id = result["documents"][0]["id"]

    wait_for_task(env["ingestion"], env["ingestion"].start([doc_id]))
    embedded_first_run = env["embedder"].embedded_texts
    assert embedded_first_run > 0

    progress = wait_for_task(env["ingestion"], env["ingestion"].start([doc_id]))
    # Документ не менялся: пропущен целиком, эмбеддинги не пересчитаны
    assert progress["files"][0]["status"] == "skipped"
    assert env["embedder"].embedded_texts == embedded_first_run


def test_force_reindex_recomputes_embeddings(env):
    result = env["documents"].save_uploads([("cats.md", SAMPLE_MD)])
    doc_id = result["documents"][0]["id"]
    wait_for_task(env["ingestion"], env["ingestion"].start([doc_id]))
    before = env["embedder"].embedded_texts

    wait_for_task(env["ingestion"], env["ingestion"].start([doc_id], force=True))
    assert env["embedder"].embedded_texts > before


def test_changed_chunk_size_triggers_recompute(env):
    result = env["documents"].save_uploads([("cats.md", SAMPLE_MD)])
    doc_id = result["documents"][0]["id"]
    wait_for_task(env["ingestion"], env["ingestion"].start([doc_id]))
    before = env["embedder"].embedded_texts

    env["config"].chunking.chunk_size = 300  # параметр индекса изменился
    progress = wait_for_task(env["ingestion"], env["ingestion"].start([doc_id]))
    assert progress["files"][0]["status"] == "done"  # не skipped
    assert env["embedder"].embedded_texts > before


def test_error_in_one_file_does_not_break_batch(env):
    ok = env["documents"].save_uploads([("cats.md", SAMPLE_MD)])
    empty = env["documents"].save_uploads([("empty.txt", b"   ")])
    ok_id = ok["documents"][0]["id"]
    bad_id = empty["documents"][0]["id"]

    progress = wait_for_task(env["ingestion"], env["ingestion"].start([bad_id, ok_id]))
    statuses = {f["doc_id"]: f["status"] for f in progress["files"]}
    assert statuses[bad_id] == "error"
    assert statuses[ok_id] == "done"
    assert progress["status"] == "done"  # батч завершился, несмотря на ошибку
    bad_doc = env["db"].get_document(bad_id)
    assert bad_doc["status"] == "error"
    assert bad_doc["error"]  # текст ошибки сохранён


def test_openapi_document_end_to_end(env):
    from pathlib import Path
    fixture = (Path(__file__).parent / "fixtures" / "openapi.yaml").read_bytes()
    result = env["documents"].save_uploads([("shop-api.yaml", fixture)])
    doc = result["documents"][0]
    assert doc["source_type"] == "api"

    wait_for_task(env["ingestion"], env["ingestion"].start([doc["id"]]))
    chunks = env["db"].get_chunks(doc["id"])
    assert len(chunks) == 3  # 1 endpoint = 1 чанк
