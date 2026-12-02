"""Поиск, чат (SSE-стриминг) и трейсы."""

import json

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from backend.app.api.deps import get_container
from backend.app.core.errors import NotFoundError
from backend.app.models.schemas import (
    AskRequest,
    AskResponse,
    ChunkHit,
    SearchRequest,
    SearchResponse,
    TraceListItem,
    TraceOut,
    UsageInfo,
)
from backend.app.services.container import ServiceContainer
from backend.app.services.eval import answer_is_refusal

router = APIRouter(tags=["search"])


@router.post("/api/search", response_model=SearchResponse)
def search(
    body: SearchRequest, container: ServiceContainer = Depends(get_container)
) -> SearchResponse:
    """Прямой поиск по чанкам — страница «Поисковая лаборатория»."""
    trace = container.traces.create(
        kind="search",
        question=body.query,
        params=body.model_dump(mode="json"),
    )
    trace.start_stage("Поиск")
    hits, timings = container.search.search(
        query=body.query,
        mode=body.mode,
        top_k=body.top_k,
        threshold=body.threshold,
        collection=body.filters.collection,
        source_type=body.filters.source_type,
        doc_id=body.filters.doc_id,
        use_mmr=body.use_mmr,
        mmr_lambda=body.mmr_lambda,
        use_reranker=body.use_reranker,
    )
    trace.end_stage(found=len(hits), timings_ms=timings)
    trace.chunks = hits
    trace_id = container.traces.save(trace)
    return SearchResponse(
        results=[ChunkHit(**h) for h in hits],
        trace_id=trace_id,
        timings_ms=timings,
    )


@router.post("/api/ask")
async def ask(body: AskRequest, container: ServiceContainer = Depends(get_container)):
    """Вопрос ассистенту.

    stream=true (по умолчанию) → SSE-поток событий (token, citations,
    usage, done, error); stream=false → обычный JSON AskResponse.
    """
    events = container.chat.ask(
        question=body.question,
        session_id=body.session_id,
        use_history=body.use_history,
        collection=body.collection,
        compare_no_rag=body.compare_no_rag,
        overrides=body.overrides,
        use_cache=body.use_cache,
        no_rag=body.no_rag,
    )

    if body.stream:
        async def sse_stream():
            async for event in events:
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

        return StreamingResponse(sse_stream(), media_type="text/event-stream")

    # Не-стриминговый режим: собираем события в один ответ
    answer_parts: list[str] = []
    citations: list = []
    usage: dict = {}
    trace_id = ""
    answer_no_rag = None
    cached = False
    async for event in events:
        if event["type"] == "token":
            answer_parts.append(event["text"])
        elif event["type"] == "citations":
            citations = event["citations"]
        elif event["type"] == "answer_no_rag":
            answer_no_rag = event["text"]
        elif event["type"] == "usage":
            usage = {k: v for k, v in event.items() if k != "type"}
        elif event["type"] == "done":
            trace_id = event["trace_id"]
            cached = event.get("cached", False)
        elif event["type"] == "error":
            from backend.app.core.errors import AppError

            raise AppError(event["error"], event.get("hint", ""))
    answer = "".join(answer_parts).strip()
    return AskResponse(
        answer=answer,
        refused=answer_is_refusal(answer),
        answer_no_rag=answer_no_rag,
        citations=citations,
        trace_id=trace_id,
        usage=UsageInfo(**usage) if usage else UsageInfo(estimated=True),
        cached=cached,
    )


@router.get("/api/trace/{trace_id}", response_model=TraceOut)
@router.get("/api/traces/{trace_id}", response_model=TraceOut)
def get_trace(
    trace_id: str, container: ServiceContainer = Depends(get_container)
) -> TraceOut:
    trace = container.traces.get(trace_id)
    if trace is None:
        raise NotFoundError(
            "Трейс не найден.",
            hint="Список последних трейсов — на странице «Статистика».",
        )
    return TraceOut(**trace)


@router.get("/api/traces", response_model=list[TraceListItem])
def recent_traces(
    limit: int = 20, container: ServiceContainer = Depends(get_container)
) -> list[TraceListItem]:
    return [TraceListItem(**t) for t in container.traces.recent(limit)]


@router.get("/api/chunks/{chunk_id}", response_model=ChunkHit)
def get_chunk(
    chunk_id: str, container: ServiceContainer = Depends(get_container)
) -> ChunkHit:
    """Полный текст чанка с метаданными - для MCP-инструмента get_chunk."""
    hits = container.search.hydrate([(chunk_id, 0.0)])
    if not hits:
        raise NotFoundError(
            f"Чанк «{chunk_id}» не найден.",
            hint="id чанков возвращает поиск (POST /api/search, поле chunk_id).",
        )
    return ChunkHit(**hits[0])


@router.delete("/api/traces")
def clear_traces(container: ServiceContainer = Depends(get_container)) -> dict:
    """Удалить все трейсы (в них хранятся полные промпты и куски документов)."""
    container.traces.clear()
    return {"cleared": "traces"}
