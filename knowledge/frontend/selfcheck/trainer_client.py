"""Клиент API тренажёра Serenity (сервис shop, маршруты /trainer/...).

Адрес берётся из TRAINER_URL: в docker compose это http://shop:8080,
при локальном запуске по умолчанию http://localhost:8080.
"""

from __future__ import annotations

import os
from typing import Any

import httpx

DEFAULT_URL = "http://localhost:8080"


class TrainerError(Exception):
    """Ошибка тренажёра с человеческим текстом."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


class TrainerClient:
    def __init__(self, base_url: str | None = None, timeout: float = 90.0) -> None:
        self.base_url = (base_url or os.getenv("TRAINER_URL") or DEFAULT_URL).rstrip("/")
        self.public_url = (os.getenv("TRAINER_PUBLIC_URL") or self.base_url).rstrip("/")
        self._client = httpx.Client(base_url=self.base_url, timeout=timeout,
                                    params={"lang": "ru"})

    def _request(self, method: str, path: str, token: str | None = None, **kwargs: Any) -> Any:
        headers = {"X-Trainer-Token": token} if token else {}
        try:
            response = self._client.request(method, path, headers=headers, **kwargs)
        except httpx.ConnectError:
            raise TrainerError(
                f"Тренажёр недоступен по адресу {self.base_url}. Запустите стенд: "
                "make up (сервис shop) или задайте TRAINER_URL."
            ) from None
        except httpx.TimeoutException:
            raise TrainerError(
                "Тренажёр не ответил вовремя. Попробуйте ещё раз через минуту."
            ) from None
        if response.status_code >= 400:
            try:
                message = response.json()["error"]["message"]
            except (ValueError, KeyError, TypeError):
                message = f"HTTP {response.status_code}"
            raise TrainerError(message, response.status_code)
        return response.json()

    def create_token(self, nickname: str) -> dict[str, Any]:
        return self._request("POST", "/trainer/token", json={"nickname": nickname})

    def me(self, token: str) -> dict[str, Any]:
        return self._request("GET", "/trainer/api/me", token)

    def tasks(self, token: str | None) -> list[dict[str, Any]]:
        return self._request("GET", "/trainer/api/tasks", token)["tasks"]

    def knowledge_questions(self) -> list[dict[str, Any]]:
        return self._request("GET", "/trainer/api/tasks/knowledge/questions")

    def submit(self, token: str, task_id: str, body: Any) -> dict[str, Any]:
        return self._request("POST", f"/trainer/api/tasks/{task_id}/submit", token, json=body)

    def submit_allure(self, token: str, archive: bytes, test: str) -> dict[str, Any]:
        return self._request(
            "POST", "/trainer/api/tasks/bughunt/submit-allure", token,
            files={"archive": ("allure-results.zip", archive, "application/zip")},
            data={"test": test},
        )

    def triage_run_zip(self) -> bytes:
        try:
            response = self._client.get("/trainer/api/tasks/triage/run.zip")
        except httpx.HTTPError:
            raise TrainerError(
                "Не удалось скачать прогон для разбора: тренажёр недоступен."
            ) from None
        if response.status_code >= 400:
            raise TrainerError(f"HTTP {response.status_code}", response.status_code)
        return response.content
