"""Документы, коллекции и индексация."""

from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, UploadFile

from backend.app.api.deps import get_container
from backend.app.core.constants import DEFAULT_COLLECTION
from backend.app.core.errors import AppError
from backend.app.models.schemas import (
    CollectionOut,
    CreateCollectionRequest,
    DocumentOut,
    IndexProgress,
    IndexRequest,
    IndexTaskOut,
    UploadResponse,
)
from backend.app.services.container import ServiceContainer

router = APIRouter(tags=["documents"])


def _doc_out(doc: dict) -> DocumentOut:
    return DocumentOut(
        id=doc["id"],
        filename=doc["filename"],
        filetype=doc["filetype"],
        source_type=doc["source_type"],
        collection=doc["collection"],
        status=doc["status"],
        error=doc["error"],
        size_bytes=doc["size_bytes"],
        num_pages=doc["num_pages"],
        ocr_used=bool(doc["ocr_used"]),
        chunk_count=doc.get("chunk_count", 0),
        created_at=doc["created_at"],
        indexed_at=doc["indexed_at"],
    )


@router.post("/api/documents", response_model=UploadResponse)
async def upload_documents(
    files: Annotated[list[UploadFile], File(description="Файлы или zip-архивы")],
    collection: Annotated[str, Form()] = DEFAULT_COLLECTION,
    force_ocr: Annotated[bool, Form()] = False,
    container: ServiceContainer = Depends(get_container),
) -> UploadResponse:
    """Загрузка файлов. Папку с документами или репозиторий — упакуйте в zip."""
    payload = []
    for file in files:
        content = await file.read()
        payload.append((file.filename or "file", content))
    result = container.documents.save_uploads(payload, collection, force_ocr)
    return UploadResponse(
        documents=[_doc_out(d) for d in result["documents"]],
        updated=result["updated"],
        errors=result["errors"],
    )


@router.get("/api/documents", response_model=list[DocumentOut])
def list_documents(
    collection: str | None = None,
    container: ServiceContainer = Depends(get_container),
) -> list[DocumentOut]:
    return [_doc_out(d) for d in container.documents.list_documents(collection)]


@router.delete("/api/documents/{doc_id}")
def delete_document(
    doc_id: str, container: ServiceContainer = Depends(get_container)
) -> dict:
    container.documents.delete_document(doc_id)
    return {"deleted": doc_id}


# ── коллекции ────────────────────────────────────────────────────────


@router.get("/api/collections", response_model=list[CollectionOut])
def list_collections(
    container: ServiceContainer = Depends(get_container),
) -> list[CollectionOut]:
    return [CollectionOut(**c) for c in container.db.list_collections()]


@router.post("/api/collections", response_model=CollectionOut)
def create_collection(
    body: CreateCollectionRequest,
    container: ServiceContainer = Depends(get_container),
) -> CollectionOut:
    container.db.ensure_collection(body.name)
    return CollectionOut(name=body.name, documents=0, chunks=0)


@router.delete("/api/collections/{name}")
def delete_collection(
    name: str, container: ServiceContainer = Depends(get_container)
) -> dict:
    """Удалить коллекцию вместе со всеми её документами."""
    docs = container.documents.list_documents(collection=name)
    for doc in docs:
        container.documents.delete_document(doc["id"])
    container.db.delete_collection(name)
    return {"deleted": name, "documents_removed": len(docs)}


# ── индексация ───────────────────────────────────────────────────────


@router.post("/api/index", response_model=IndexTaskOut)
def start_indexing(
    body: IndexRequest, container: ServiceContainer = Depends(get_container)
) -> IndexTaskOut:
    if not body.all and not body.doc_ids:
        raise AppError(
            "Не указано, что индексировать.",
            hint="Передайте doc_ids или all=true.",
        )
    doc_ids = None if body.all else body.doc_ids
    task_id = container.ingestion.start(doc_ids, force=body.force)
    return IndexTaskOut(task_id=task_id)


@router.get("/api/index/{task_id}", response_model=IndexProgress)
def indexing_progress(
    task_id: str, container: ServiceContainer = Depends(get_container)
) -> IndexProgress:
    return IndexProgress(**container.ingestion.progress(task_id))
