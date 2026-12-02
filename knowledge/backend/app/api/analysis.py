"""Анализ документации: ревью коллекции фичи по QA-критериям."""

import json

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from backend.app.api.deps import get_container
from backend.app.services.chat import ANALYSIS_CHECKS
from backend.app.services.container import ServiceContainer

router = APIRouter(tags=["analysis"])


class AnalyzeRequest(BaseModel):
    collection: str = Field(min_length=1)
    checks: list[str] = Field(default_factory=list)  # пусто = все критерии
    # Подмешивать ли связанные места из остальных коллекций продукта
    include_product_context: bool = True


@router.get("/api/analyze/checks")
def list_checks() -> list[dict[str, str]]:
    """Доступные критерии анализа — для чекбоксов в UI."""
    return [
        {"id": key, "title": title, "description": description}
        for key, (title, description) in ANALYSIS_CHECKS.items()
    ]


@router.post("/api/analyze")
async def analyze(
    body: AnalyzeRequest, container: ServiceContainer = Depends(get_container)
):
    """SSE-поток отчёта: события token, notice, citations, usage, done, error."""
    events = container.chat.analyze_collection(
        body.collection, body.checks,
        include_product_context=body.include_product_context,
    )

    async def sse_stream():
        async for event in events:
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

    return StreamingResponse(sse_stream(), media_type="text/event-stream")
