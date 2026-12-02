"""Точка входа backend.

Запуск для разработки:
    uv run uvicorn backend.app.main:app --reload --port 8000

Приложение стартует без единого API-ключа: ключи нужны только в момент
обращения к выбранному облачному провайдеру LLM.
"""

from __future__ import annotations

import os
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from loguru import logger

from backend.app.api import (
    analysis,
    documents,
    eval,
    generators,
    health,
    history,
    search,
    settings,
    stats,
)
from backend.app.core.constants import APP_NAME, APP_VERSION
from backend.app.core.errors import AppError
from backend.app.core.logging import configure_logging
from backend.app.services.autoload import autoload
from backend.app.services.container import ServiceContainer


def create_app(container: ServiceContainer | None = None) -> FastAPI:
    """Фабрика приложения. Тесты передают свой контейнер с фейками."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        configure_logging()
        app.state.container = container or ServiceContainer()
        logger.info("{} v{} запущен", APP_NAME, APP_VERSION)
        try:
            autoload(app.state.container)
        except Exception:  # автозагрузка не должна мешать старту API
            logger.exception("Автозагрузка документов не удалась")
        yield
        app.state.container.close()

    app = FastAPI(
        title=APP_NAME,
        version=APP_VERSION,
        description="База знаний QA.GURU AI Workbench: индексация документов, "
                    "гибридный поиск, ответы со ссылками, трейсы, eval и генераторы",
        lifespan=lifespan,
    )

    # CORS: браузер с backend напрямую не общается (запросы делает сервер
    # Streamlit), поэтому по умолчанию разрешаем только локальные адреса.
    # Для нестандартного деплоя: CORS_ORIGINS="https://my.host" в окружении.
    cors_origins = os.getenv(
        "CORS_ORIGINS",
        "http://localhost:8501,http://127.0.0.1:8501",
    ).split(",")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[origin.strip() for origin in cors_origins],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def optional_token_auth(request: Request, call_next):
        """Опциональная защита API одним токеном.

        По умолчанию выключена (локальный инструмент). Если backend
        выставляется за пределы localhost — задайте API_AUTH_TOKEN в .env,
        и все запросы (кроме /api/health) должны прийти с заголовком
        Authorization: Bearer <токен>. Frontend подхватывает тот же токен
        из окружения автоматически.
        """
        token = os.getenv("API_AUTH_TOKEN", "")
        open_paths = ("/api/health", "/docs", "/openapi.json", "/redoc")
        if token and request.url.path.startswith("/api") \
                and not request.url.path.startswith(open_paths):
            provided = request.headers.get("Authorization", "")
            if provided != f"Bearer {token}":
                return JSONResponse(
                    status_code=401,
                    content={
                        "error": "Доступ к API защищён токеном.",
                        "hint": "Передайте заголовок Authorization: Bearer <токен> "
                                "(см. API_AUTH_TOKEN в .env).",
                    },
                )
        return await call_next(request)

    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
        """Единый формат ошибок: {"error": "...", "hint": "что сделать"}."""
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": exc.message, "hint": exc.hint},
        )

    @app.exception_handler(Exception)
    async def unexpected_error_handler(request: Request, exc: Exception) -> JSONResponse:
        # Сырые детали исключения наружу не отдаём (в них может оказаться
        # что угодно) — только идентификатор для поиска в логах
        error_id = uuid.uuid4().hex[:8]
        logger.exception("Необработанная ошибка [{}]: {}", error_id, request.url.path)
        return JSONResponse(
            status_code=500,
            content={
                "error": f"Внутренняя ошибка (id: {error_id}).",
                "hint": "Подробности — в логах backend по этому id: "
                        "`docker compose logs backend`.",
            },
        )

    for router_module in (health, documents, search, analysis, generators, settings,
                          history, eval, stats):
        app.include_router(router_module.router)

    return app


app = create_app()
