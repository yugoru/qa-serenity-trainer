"""Зависимости FastAPI: доступ к контейнеру сервисов."""

from fastapi import Request

from backend.app.services.container import ServiceContainer


def get_container(request: Request) -> ServiceContainer:
    """Контейнер создаётся в lifespan (main.py) и лежит в app.state."""
    return request.app.state.container
