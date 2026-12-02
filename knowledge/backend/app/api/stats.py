"""Статистика и «опасная зона»."""

from fastapi import APIRouter, Depends

from backend.app.api.deps import get_container
from backend.app.models.schemas import StatsResponse
from backend.app.services.container import ServiceContainer

router = APIRouter(tags=["stats"])


@router.get("/api/stats", response_model=StatsResponse)
def stats(container: ServiceContainer = Depends(get_container)) -> StatsResponse:
    return StatsResponse(**container.stats.collect())


@router.post("/api/danger/reset-index")
def reset_index(container: ServiceContainer = Depends(get_container)) -> dict:
    """Очистить векторный индекс (документы и чанки остаются).

    После этого нужна переиндексация — полезно при смене модели эмбеддингов.
    """
    container.vector_store.reset()
    container.db.state_set("index_fingerprint", "")
    for doc in container.db.list_documents():
        container.db.update_document(doc["id"], index_fingerprint=None)
    container.lexical.mark_dirty()
    return {"reset": "index"}


@router.post("/api/danger/wipe-all")
def wipe_all(container: ServiceContainer = Depends(get_container)) -> dict:
    """Удалить ВСЁ: документы, чанки, индексы, историю, трейсы, отчёты."""
    for doc in container.db.list_documents():
        try:
            container.documents.delete_document(doc["id"])
        except Exception:
            pass  # файл мог быть удалён вручную — продолжаем очистку
    container.vector_store.reset()
    container.db.wipe_all()
    container.lexical.mark_dirty()
    return {"wiped": True}
