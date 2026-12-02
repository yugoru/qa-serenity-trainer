"""История диалогов: просмотр, очистка, экспорт в Markdown."""

from fastapi import APIRouter, Depends
from fastapi.responses import PlainTextResponse

from backend.app.api.deps import get_container
from backend.app.models.schemas import HistoryMessage
from backend.app.services.container import ServiceContainer

router = APIRouter(tags=["history"])


@router.get("/api/history", response_model=list[HistoryMessage])
def get_history(
    session_id: str = "default",
    container: ServiceContainer = Depends(get_container),
) -> list[HistoryMessage]:
    return [HistoryMessage(**m) for m in container.history.get_messages(session_id)]


@router.get("/api/history/sessions", response_model=list[str])
def list_sessions(container: ServiceContainer = Depends(get_container)) -> list[str]:
    return container.history.list_sessions()


@router.delete("/api/history")
def clear_history(
    session_id: str | None = None,
    container: ServiceContainer = Depends(get_container),
) -> dict:
    container.history.clear(session_id)
    return {"cleared": session_id or "all"}


@router.get("/api/history/export", response_class=PlainTextResponse)
def export_history(
    session_id: str = "default",
    format: str = "md",
    container: ServiceContainer = Depends(get_container),
) -> str:
    """Экспорт диалога (формат пока один — Markdown)."""
    return container.history.export_markdown(session_id)
