"""Тесты SQLite-репозитория (models/db.py)."""

import pytest

from backend.app.models.db import Database


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "test.db")
    yield database
    database.close()


def _make_doc(doc_id: str = "doc1", **overrides) -> dict:
    doc = {
        "id": doc_id,
        "filename": "test.md",
        "filetype": "md",
        "source_type": "generic",
        "collection": "default",
        "sha256": "abc123",
        "size_bytes": 100,
        "status": "uploaded",
        "stored_path": "documents/doc1__test.md",
    }
    doc.update(overrides)
    return doc


def test_insert_and_get_document(db):
    db.insert_document(_make_doc())
    doc = db.get_document("doc1")
    assert doc is not None
    assert doc["filename"] == "test.md"
    assert doc["status"] == "uploaded"


def test_update_document(db):
    db.insert_document(_make_doc())
    db.update_document("doc1", status="indexed", num_pages=5)
    doc = db.get_document("doc1")
    assert doc["status"] == "indexed"
    assert doc["num_pages"] == 5


def test_find_by_sha256_for_dedup(db):
    db.insert_document(_make_doc())
    assert db.find_document_by_sha256("abc123", "default") is not None
    assert db.find_document_by_sha256("abc123", "other") is None
    assert db.find_document_by_sha256("nope", "default") is None


def test_delete_document_cascades_to_chunks(db):
    db.insert_document(_make_doc())
    db.replace_chunks(
        "doc1",
        [
            {"id": "doc1:0", "chunk_index": 0, "text": "первый", "sha256": "h0"},
            {"id": "doc1:1", "chunk_index": 1, "text": "второй", "sha256": "h1"},
        ],
    )
    assert len(db.get_chunks("doc1")) == 2
    db.delete_document("doc1")
    assert db.get_chunks("doc1") == []


def test_all_chunks_with_filters(db):
    db.insert_document(_make_doc("d1", collection="poems"))
    db.insert_document(_make_doc("d2", collection="shop", source_type="jira"))
    db.replace_chunks("d1", [{"id": "d1:0", "chunk_index": 0, "text": "стихи", "sha256": "a"}])
    db.replace_chunks("d2", [{"id": "d2:0", "chunk_index": 0, "text": "баг", "sha256": "b"}])

    assert len(db.all_chunks()) == 2
    poems = db.all_chunks(collection="poems")
    assert len(poems) == 1
    assert poems[0]["text"] == "стихи"
    jira = db.all_chunks(source_type="jira")
    assert len(jira) == 1
    assert jira[0]["collection"] == "shop"


def test_get_chunks_by_ids_preserves_order(db):
    db.insert_document(_make_doc())
    db.replace_chunks(
        "doc1",
        [
            {"id": f"doc1:{i}", "chunk_index": i, "text": f"чанк {i}", "sha256": str(i)}
            for i in range(3)
        ],
    )
    result = db.get_chunks_by_ids(["doc1:2", "doc1:0"])
    assert [c["id"] for c in result] == ["doc1:2", "doc1:0"]


def test_collections(db):
    db.ensure_collection("default")
    db.ensure_collection("default")  # повторный вызов не создаёт дубль
    db.insert_document(_make_doc())
    cols = db.list_collections()
    assert len(cols) == 1
    assert cols[0]["documents"] == 1


def test_history_roundtrip(db):
    db.add_history_message(
        {"id": "m1", "session_id": "s1", "role": "user", "content": "вопрос"}
    )
    db.add_history_message(
        {"id": "m2", "session_id": "s1", "role": "assistant", "content": "ответ",
         "citations": [{"number": 1}], "trace_id": "t1"}
    )
    history = db.get_history("s1")
    assert [m["role"] for m in history] == ["user", "assistant"]
    db.delete_history("s1")
    assert db.get_history("s1") == []


def test_trace_roundtrip(db):
    db.save_trace(
        {
            "id": "t1", "kind": "ask", "question": "почему?",
            "stages": [{"name": "retrieval", "duration_ms": 12.5}],
            "usage": {"prompt_tokens": 10},
        }
    )
    trace = db.get_trace("t1")
    assert trace["question"] == "почему?"
    stats = db.trace_stats()
    assert stats["questions_asked"] == 1


def test_state(db):
    assert db.state_get("index_fingerprint") is None
    db.state_set("index_fingerprint", "abc")
    db.state_set("index_fingerprint", "def")
    assert db.state_get("index_fingerprint") == "def"


def test_wipe_all(db):
    db.insert_document(_make_doc())
    db.state_set("k", "v")
    db.wipe_all()
    assert db.counts()["documents"] == 0
    assert db.state_get("k") is None
