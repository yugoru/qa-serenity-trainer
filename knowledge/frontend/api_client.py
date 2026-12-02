"""APIClient — единственная точка общения frontend с backend.

Все страницы Streamlit ходят в REST API только через этот модуль.
Ошибки backend приходят в едином формате {"error", "hint"} и
превращаются в APIError — страницы показывают оба поля пользователю.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from typing import Any

import httpx

DEFAULT_BACKEND_URL = "http://localhost:8000"


class APIError(Exception):
    """Ошибка backend с человеческой подсказкой."""

    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.message = message
        self.hint = hint


class APIClient:
    def __init__(self, base_url: str | None = None, timeout: float = 600.0):
        self.base_url = (base_url or os.getenv("BACKEND_URL", DEFAULT_BACKEND_URL)).rstrip("/")
        # Если backend защищён токеном (API_AUTH_TOKEN в .env) —
        # frontend подхватывает тот же токен из окружения
        headers = {}
        token = os.getenv("API_AUTH_TOKEN", "")
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._client = httpx.Client(base_url=self.base_url, timeout=timeout, headers=headers)

    # ── низкоуровневые помощники ─────────────────────────────────────

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = self._client.request(method, path, **kwargs)
        except httpx.ConnectError as exc:
            raise APIError(
                "Без паники: Backend недоступен.",
                hint="Запустите backend: `docker compose up` или "
                     "`uv run uvicorn backend.app.main:app --port 8000`.",
            ) from exc
        if response.status_code >= 400:
            self._raise_api_error(response)
        if response.headers.get("content-type", "").startswith("application/json"):
            return response.json()
        return response.text

    @staticmethod
    def _raise_api_error(response: httpx.Response) -> None:
        try:
            body = response.json()
            raise APIError(body.get("error", response.text), body.get("hint", ""))
        except (json.JSONDecodeError, KeyError, AttributeError):
            raise APIError(f"Ошибка backend (HTTP {response.status_code})",
                           response.text[:300]) from None

    # ── health и статистика ──────────────────────────────────────────

    def health(self) -> dict:
        return self._request("GET", "/api/health")

    def stats(self) -> dict:
        return self._request("GET", "/api/stats")

    # ── документы ────────────────────────────────────────────────────

    def upload_documents(
        self, files: list[tuple[str, bytes]], collection: str, force_ocr: bool = False
    ) -> dict:
        return self._request(
            "POST", "/api/documents",
            files=[("files", (name, content)) for name, content in files],
            data={"collection": collection, "force_ocr": str(force_ocr).lower()},
        )

    def list_documents(self, collection: str | None = None) -> list[dict]:
        params = {"collection": collection} if collection else {}
        return self._request("GET", "/api/documents", params=params)

    def delete_document(self, doc_id: str) -> dict:
        return self._request("DELETE", f"/api/documents/{doc_id}")

    # ── коллекции ────────────────────────────────────────────────────

    def list_collections(self) -> list[dict]:
        return self._request("GET", "/api/collections")

    def create_collection(self, name: str) -> dict:
        return self._request("POST", "/api/collections", json={"name": name})

    def delete_collection(self, name: str) -> dict:
        return self._request("DELETE", f"/api/collections/{name}")

    # ── индексация ───────────────────────────────────────────────────

    def start_indexing(
        self, doc_ids: list[str] | None = None, all_docs: bool = False, force: bool = False
    ) -> str:
        result = self._request(
            "POST", "/api/index",
            json={"doc_ids": doc_ids, "all": all_docs, "force": force},
        )
        return result["task_id"]

    def indexing_progress(self, task_id: str) -> dict:
        return self._request("GET", f"/api/index/{task_id}")

    # ── поиск и чат ──────────────────────────────────────────────────

    def search(self, **params: Any) -> dict:
        return self._request("POST", "/api/search", json=params)

    def ask_stream(self, **params: Any) -> Iterator[dict]:
        """Стриминг ответа: генератор событий (token, citations, usage, done)."""
        params["stream"] = True
        try:
            with self._client.stream("POST", "/api/ask", json=params) as response:
                if response.status_code >= 400:
                    response.read()
                    self._raise_api_error(response)
                for line in response.iter_lines():
                    if line.startswith("data: "):
                        yield json.loads(line[len("data: "):])
        except httpx.ConnectError as exc:
            raise APIError(
                "Без паники: Backend недоступен.",
                hint="Запустите backend и обновите страницу.",
            ) from exc

    def ask(self, **params: Any) -> dict:
        params["stream"] = False
        return self._request("POST", "/api/ask", json=params)

    # ── анализ документации ──────────────────────────────────────────

    def analysis_checks(self) -> list[dict]:
        return self._request("GET", "/api/analyze/checks")

    def analyze_stream(
        self, collection: str, checks: list[str],
        include_product_context: bool = True,
    ) -> Iterator[dict]:
        """Стриминг отчёта ревью документации по коллекции."""
        try:
            with self._client.stream(
                "POST", "/api/analyze",
                json={"collection": collection, "checks": checks,
                      "include_product_context": include_product_context},
            ) as response:
                if response.status_code >= 400:
                    response.read()
                    self._raise_api_error(response)
                for line in response.iter_lines():
                    if line.startswith("data: "):
                        yield json.loads(line[len("data: "):])
        except httpx.ConnectError as exc:
            raise APIError(
                "Без паники: Backend недоступен.",
                hint="Запустите backend и обновите страницу.",
            ) from exc

    # ── трейсы ───────────────────────────────────────────────────────

    def trace(self, trace_id: str) -> dict:
        return self._request("GET", f"/api/trace/{trace_id}")

    def recent_traces(self, limit: int = 20) -> list[dict]:
        return self._request("GET", "/api/traces", params={"limit": limit})

    def clear_traces(self) -> dict:
        return self._request("DELETE", "/api/traces")

    # ── настройки ────────────────────────────────────────────────────

    def get_settings(self) -> dict:
        return self._request("GET", "/api/settings")

    def update_settings(self, partial_config: dict) -> dict:
        return self._request("PUT", "/api/settings", json={"config": partial_config})

    def export_settings(self) -> dict:
        return self._request("GET", "/api/settings/export")

    def import_settings(self, profile: dict) -> dict:
        return self._request("POST", "/api/settings/import", json=profile)

    def llm_models(self) -> dict:
        return self._request("GET", "/api/settings/llm-models")

    def ollama_pull_stream(self, model: str) -> Iterator[dict]:
        """Скачивание модели в Ollama: генератор событий прогресса."""
        try:
            with self._client.stream(
                "POST", "/api/settings/ollama-pull", json={"model": model}
            ) as response:
                if response.status_code >= 400:
                    response.read()
                    self._raise_api_error(response)
                for line in response.iter_lines():
                    if line.startswith("data: "):
                        yield json.loads(line[len("data: "):])
        except httpx.ConnectError as exc:
            raise APIError("Без паники: Backend недоступен.",
                           hint="Запустите backend и обновите страницу.") from exc

    # ── история ──────────────────────────────────────────────────────

    def history(self, session_id: str = "default") -> list[dict]:
        return self._request("GET", "/api/history", params={"session_id": session_id})

    def clear_history(self, session_id: str | None = None) -> dict:
        params = {"session_id": session_id} if session_id else {}
        return self._request("DELETE", "/api/history", params=params)

    def export_history(self, session_id: str = "default") -> str:
        return self._request(
            "GET", "/api/history/export",
            params={"session_id": session_id, "format": "md"},
        )

    # ── eval ─────────────────────────────────────────────────────────

    def eval_datasets(self) -> list[str]:
        return self._request("GET", "/api/eval/datasets")

    def run_eval(self, **params: Any) -> dict:
        return self._request("POST", "/api/eval/run", json=params)

    def start_autotune(self, dataset: str, collection: str | None,
                       max_experiments: int) -> str:
        return self._request(
            "POST", "/api/autotune",
            json={"dataset": dataset, "collection": collection,
                  "max_experiments": max_experiments},
        )["task_id"]

    def autotune_progress(self, task_id: str) -> dict:
        return self._request("GET", f"/api/autotune/{task_id}")

    def eval_reports(self) -> list[dict]:
        return self._request("GET", "/api/eval/reports")

    def eval_report(self, run_id: str) -> dict:
        return self._request("GET", f"/api/eval/reports/{run_id}")

    def export_eval_report(self, run_id: str) -> str:
        return self._request("GET", f"/api/eval/reports/{run_id}/export")

    # ── опасная зона ─────────────────────────────────────────────────

    def reset_index(self) -> dict:
        return self._request("POST", "/api/danger/reset-index")

    def wipe_all(self) -> dict:
        return self._request("POST", "/api/danger/wipe-all")
