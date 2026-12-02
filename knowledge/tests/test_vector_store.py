"""Тесты VectorStore (обёртка над Chroma)."""

import pytest

from backend.app.core.errors import EmbeddingModelMismatchError
from backend.app.services.vector_store import VectorStore


@pytest.fixture
def store(tmp_path):
    return VectorStore(tmp_path / "chroma")


def test_upsert_and_query(store):
    store.upsert(
        "model-a",
        ids=["c1", "c2"],
        embeddings=[[1.0, 0.0], [0.0, 1.0]],
        metadatas=[{"doc_id": "d1", "collection": "default"}] * 2,
    )
    results = store.query("model-a", [1.0, 0.0], top_k=2)
    assert results[0][0] == "c1"  # ближайший — тот же вектор
    assert results[0][1] > results[1][1]  # и его score выше


def test_model_mismatch_raises_friendly_error(store):
    store.upsert("model-a", ["c1"], [[1.0, 0.0]], [{"doc_id": "d1"}])
    with pytest.raises(EmbeddingModelMismatchError) as exc:
        store.query("model-b", [1.0, 0.0], top_k=1)
    assert "несовместимы" in str(exc.value)
    assert "переиндекс" in exc.value.hint.lower()


def test_query_with_where_filter(store):
    store.upsert(
        "m",
        ids=["c1", "c2"],
        embeddings=[[1.0, 0.0], [1.0, 0.1]],
        metadatas=[
            {"doc_id": "d1", "collection": "poems"},
            {"doc_id": "d2", "collection": "shop"},
        ],
    )
    results = store.query("m", [1.0, 0.0], top_k=5, where={"collection": "shop"})
    assert [r[0] for r in results] == ["c2"]


def test_delete_by_doc(store):
    store.upsert(
        "m",
        ids=["c1", "c2"],
        embeddings=[[1.0, 0.0], [0.0, 1.0]],
        metadatas=[{"doc_id": "d1"}, {"doc_id": "d2"}],
    )
    store.delete_by_doc("d1")
    assert store.count() == 1
    assert store.existing_ids(["c1", "c2"]) == {"c2"}


def test_get_embeddings_for_mmr(store):
    store.upsert("m", ["c1"], [[0.5, 0.5]], [{"doc_id": "d1"}])
    vectors = store.get_embeddings(["c1"])
    assert "c1" in vectors
    assert len(vectors["c1"]) == 2


def test_reset_allows_new_model(store):
    store.upsert("model-a", ["c1"], [[1.0]], [{"doc_id": "d1"}])
    store.reset()
    # после reset можно индексировать другой моделью
    store.upsert("model-b", ["c1"], [[1.0]], [{"doc_id": "d1"}])
    assert store.index_model() == "model-b"


def test_build_where():
    assert VectorStore.build_where({"collection": None}) is None
    assert VectorStore.build_where({"collection": "shop"}) == {"collection": "shop"}
    assert VectorStore.build_where({"collection": "shop", "doc_id": "d1"}) == {
        "$and": [{"collection": "shop"}, {"doc_id": "d1"}]
    }
