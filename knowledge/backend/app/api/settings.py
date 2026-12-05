"""Настройки, профили, модели Ollama (список и скачивание)."""

import json
from typing import Any

import httpx
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from backend.app.api.deps import get_container
from backend.app.core.errors import AppError
from backend.app.core.settings import resolve_llm_connection
from backend.app.models.schemas import (
    LLMProviderPresetOut,
    OllamaModelsResponse,
    SettingsOut,
    SettingsUpdate,
)
from backend.app.services.container import ServiceContainer

router = APIRouter(tags=["settings"])


def _settings_out(container: ServiceContainer) -> SettingsOut:
    stale, reason = container.settings.index_stale()
    return SettingsOut(
        config=container.settings.export_profile(),
        llm_presets=[
            LLMProviderPresetOut(**p) for p in container.settings.llm_presets_for_ui()
        ],
        index_stale=stale,
        index_stale_reason=reason,
        default_system_prompt=container.settings.default_system_prompt(),
    )


@router.get("/api/settings", response_model=SettingsOut)
def get_settings(container: ServiceContainer = Depends(get_container)) -> SettingsOut:
    return _settings_out(container)


@router.put("/api/settings", response_model=SettingsOut)
def update_settings(
    body: SettingsUpdate, container: ServiceContainer = Depends(get_container)
) -> SettingsOut:
    container.settings.update(body.config)
    return _settings_out(container)


# Версия формата профиля: поднимаем при несовместимых изменениях AppConfig
PROFILE_VERSION = 1


@router.get("/api/settings/export")
def export_profile(container: ServiceContainer = Depends(get_container)) -> dict[str, Any]:
    return {"profile_version": PROFILE_VERSION, **container.settings.export_profile()}


@router.post("/api/settings/import", response_model=SettingsOut)
def import_profile(
    body: dict[str, Any], container: ServiceContainer = Depends(get_container)
) -> SettingsOut:
    version = body.pop("profile_version", PROFILE_VERSION)
    if version > PROFILE_VERSION:
        raise AppError(
            f"Профиль создан более новой версией приложения (формат {version}).",
            hint="Обновите knowledge или экспортируйте профиль заново "
                 "из текущей версии.",
        )
    container.settings.import_profile(body)
    return _settings_out(container)


class OllamaPullRequest(BaseModel):
    model: str = Field(min_length=1)


@router.post("/api/settings/ollama-pull")
async def ollama_pull(
    body: OllamaPullRequest, container: ServiceContainer = Depends(get_container)
):
    """Скачать модель в Ollama прямо из настроек (SSE-прогресс).

    События: {"status": ..., "completed": байт, "total": байт} … {"status": "success"}.
    """
    config = container.settings.config.llm
    if config.provider != "ollama":
        raise AppError(
            "Скачивание моделей доступно только для провайдера Ollama.",
            hint="Выберите провайдера «Ollama» в Настройках → LLM и сохраните.",
        )
    base_url = resolve_llm_connection(config, container.secrets).base_url
    # /v1 — OpenAI-совместимый слой; скачивание — в нативном API Ollama
    native_base = base_url.removesuffix("/v1")

    async def sse_stream():
        try:
            async with httpx.AsyncClient(timeout=None) as http, http.stream(
                "POST", f"{native_base}/api/pull",
                json={"name": body.model},
            ) as response:
                if response.status_code >= 400:
                    text = (await response.aread()).decode("utf-8", "replace")
                    yield ("data: " + json.dumps(
                        {"status": "error",
                         "error": f"Ollama ответил ошибкой: {text[:200]}",
                         "hint": "Проверьте имя модели на ollama.com/library."},
                        ensure_ascii=False) + "\n\n")
                    return
                async for line in response.aiter_lines():
                    if not line.strip():
                        continue
                    payload = json.loads(line)
                    event = {
                        "status": payload.get("status", ""),
                        "completed": payload.get("completed", 0),
                        "total": payload.get("total", 0),
                    }
                    if "error" in payload:
                        event = {"status": "error", "error": payload["error"],
                                 "hint": "Проверьте имя модели "
                                         "на ollama.com/library."}
                    yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
        except httpx.ConnectError:
            yield ("data: " + json.dumps(
                {"status": "error", "error": "Ollama недоступен.",
                 "hint": "Запустите профиль с локальной LLM: "
                         "`docker compose --profile local-llm up`."},
                ensure_ascii=False) + "\n\n")

    return StreamingResponse(sse_stream(), media_type="text/event-stream")


@router.get("/api/settings/llm-models", response_model=OllamaModelsResponse)
async def list_llm_models(
    container: ServiceContainer = Depends(get_container),
) -> OllamaModelsResponse:
    """Список моделей текущего LLM-провайдера (для Ollama — скачанные)."""
    try:
        models = await container.get_llm().list_models()
        return OllamaModelsResponse(models=models)
    except AppError as exc:
        return OllamaModelsResponse(models=[], error=exc.message, hint=exc.hint)
