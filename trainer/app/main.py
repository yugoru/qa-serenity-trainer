"""ASGI entry point: `uvicorn app.main:create_app --factory`."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

from .api.shop import router as shop_router
from .api.hooks import internal, test_api
from .config import InstanceConfig, Settings, load_settings
from .core import Shop, build_shop, current_request
from .db import migrate
from .errors import ApiError, error_body, error_response, message, request_lang, validation_error
from .seed import seed

log = logging.getLogger("serenity")


def _ensure_seeded(shop: Shop) -> None:
    with shop.engine.begin() as conn:
        conn.exec_driver_sql("SELECT pg_advisory_xact_lock(hashtext('serenity-reset'))")
        if conn.execute(text("SELECT count(*) FROM sys_state")).scalar() == 0:
            seed(conn, datetime.now(UTC))


def create_instance_app(shop: Shop, *, force_test_api: bool = False) -> FastAPI:
    app = FastAPI(title="Serenity", openapi_url=None, docs_url=None, redoc_url=None)
    app.state.shop = shop
    app.include_router(shop_router)
    if shop.settings.test_api or force_test_api:
        app.include_router(test_api)
    app.include_router(internal)

    @app.get("/health", include_in_schema=False)
    def health() -> dict:
        return {"status": "ok"}

    @app.middleware("http")
    async def remember_request(request: Request, call_next):
        token = current_request.set((request.method, request.url.path))
        try:
            return await call_next(request)
        finally:
            current_request.reset(token)

    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError):
        return error_response(request, exc)

    @app.exception_handler(RequestValidationError)
    async def request_validation(request: Request, exc: RequestValidationError):
        return error_response(request, validation_error(list(exc.errors())))

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        if exc.status_code == 404:
            return JSONResponse(
                status_code=404, content=error_body("NOT_FOUND", message("not_found", request_lang(request)))
            )
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail}, headers=exc.headers)

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception):
        log.exception("unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500, content=error_body("INTERNAL_ERROR", message("internal", request_lang(request)))
        )

    return app


def create_app(settings: Settings | None = None) -> FastAPI:
    logging.basicConfig(level=logging.INFO)
    settings = settings or load_settings()
    shops = [build_shop(cfg, settings) for cfg in settings.instances]
    for shop in shops:
        applied = migrate(shop.engine, shop.config.schema)
        if applied:
            log.info("instance %s: applied migrations %s", shop.name, applied)
        _ensure_seeded(shop)
    primary = create_instance_app(shops[0])
    if settings.trainer:
        _attach_trainer(primary, settings)
    for shop in shops[1:]:
        primary.mount(f"/instances/{shop.name}", create_instance_app(shop))
    log.info("instances: %s", ", ".join(f"{s.name}({s.config.schema})" for s in shops))
    return primary


def _attach_trainer(primary: FastAPI, settings: Settings) -> None:
    """Task server. Replays run on two private instances that are not reachable over HTTP."""
    from .trainer.api import install
    from .trainer.service import Trainer

    pair = []
    for name, profile in (("replay_on", "on"), ("replay_off", "off")):
        shop = build_shop(InstanceConfig(name, profile, f"shop_{name}"), settings)
        migrate(shop.engine, shop.config.schema)
        _ensure_seeded(shop)
        pair.append((shop, create_instance_app(shop, force_test_api=True)))
    primary.state.trainer = Trainer(settings.database_url, pair[0], pair[1])
    install(primary)
