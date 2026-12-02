"""Генераторы: реестр и запуск (SSE-поток или JSON)."""

import json
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from backend.app.api.deps import get_container
from backend.app.core.errors import AppError
from backend.app.services.container import ServiceContainer

router = APIRouter(tags=["generators"])


class GenerateRequest(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    # Подмешать фрагменты из базы знаний (поиск по тексту поля docs_query_field)
    use_docs: bool = False
    collection: str | None = None
    top_k: int | None = Field(None, ge=1, le=20)
    stream: bool = True


@router.get("/api/generators")
def list_generators(container: ServiceContainer = Depends(get_container)) -> list[dict]:
    return container.generators.list()


@router.post("/api/generators/{gen_id}/run")
async def run_generator(
    gen_id: str, body: GenerateRequest,
    container: ServiceContainer = Depends(get_container),
):
    """stream=true - SSE (notice, token, citations, usage, done, error); иначе JSON."""
    events = container.generators.run(
        gen_id, body.values, use_docs=body.use_docs,
        collection=body.collection, top_k=body.top_k,
    )
    if body.stream:
        async def sse_stream():
            async for event in events:
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

        return StreamingResponse(sse_stream(), media_type="text/event-stream")

    output: list[str] = []
    result: dict[str, Any] = {"generator": gen_id, "notices": [], "citations": [],
                              "usage": {}, "trace_id": None}
    async for event in events:
        kind = event["type"]
        if kind == "token":
            output.append(event["text"])
        elif kind == "notice":
            result["notices"].append(event["text"])
        elif kind == "citations":
            result["citations"] = event["citations"]
        elif kind == "usage":
            result["usage"] = {k: v for k, v in event.items() if k != "type"}
        elif kind == "done":
            result["trace_id"] = event["trace_id"]
        elif kind == "error":
            raise AppError(event["error"], event.get("hint", ""))
    result["output"] = "".join(output).strip()
    return result
