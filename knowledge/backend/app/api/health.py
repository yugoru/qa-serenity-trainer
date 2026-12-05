"""GET /api/health — статус backend, выбранные модели, состояние индекса."""

from fastapi import APIRouter, Depends

from backend.app.api.deps import get_container
from backend.app.core.constants import APP_VERSION
from backend.app.core.settings import resolve_llm_connection
from backend.app.models.schemas import (
    EmbeddingsStatus,
    HealthResponse,
    IndexStatus,
    LLMStatus,
)
from backend.app.services.container import ServiceContainer

router = APIRouter(tags=["health"])


@router.get("/api/health", response_model=HealthResponse)
def health(container: ServiceContainer = Depends(get_container)) -> HealthResponse:
    config = container.settings.config
    connection = resolve_llm_connection(config.llm, container.secrets)
    stale, stale_reason = container.settings.index_stale()
    counts = container.db.counts()
    return HealthResponse(
        app_version=APP_VERSION,
        llm=LLMStatus(
            provider=config.llm.provider,
            base_url=connection.base_url,
            model=connection.model,
            key_required=connection.provider.needs_key,
            key_set=bool(connection.api_key),
        ),
        embeddings=EmbeddingsStatus(
            provider=config.embeddings.provider,
            model=config.embeddings.active_model,
        ),
        index=IndexStatus(
            documents=counts["documents"],
            chunks=counts["chunks"],
            stale=stale,
            stale_reason=stale_reason,
        ),
    )
