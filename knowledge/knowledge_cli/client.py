"""HTTP-клиент API knowledge для CLI и MCP-сервера.

Зависит только от httpx: CLI и MCP-сервер не тянут ML-стек и работают
с хоста против backend в Docker (или локального uvicorn).

Адрес - KNOWLEDGE_URL (по умолчанию http://localhost:8000), токен -
API_AUTH_TOKEN, если backend защищён.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx

DEFAULT_URL = "http://localhost:8000"

# Расширения, которые backend принимает на загрузку
SUPPORTED_EXTENSIONS = {
    "pdf", "docx", "pptx", "xlsx", "html", "htm", "md", "txt", "csv",
    "json", "yaml", "yml", "xml", "png", "jpg", "jpeg", "tiff", "bmp", "zip",
}
IGNORED_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".idea", ".vscode"}


class KnowledgeError(RuntimeError):
    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.message = message
        self.hint = hint

    def __str__(self) -> str:
        return f"{self.message}\n  подсказка: {self.hint}" if self.hint else self.message


class KnowledgeClient:
    def __init__(self, base_url: str | None = None, token: str | None = None,
                 timeout: float = 600.0):
        self.base_url = (base_url or os.getenv("KNOWLEDGE_URL") or DEFAULT_URL).rstrip("/")
        token = token if token is not None else os.getenv("API_AUTH_TOKEN", "")
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._http = httpx.Client(base_url=self.base_url, timeout=timeout, headers=headers)

    def close(self) -> None:
        self._http.close()

    # ── транспорт ────────────────────────────────────────────────────

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = self._http.request(method, path, **kwargs)
        except httpx.ConnectError as exc:
            raise KnowledgeError(
                f"Backend knowledge недоступен по адресу {self.base_url}.",
                hint="Поднимите его: `make up` (или `docker compose --profile core up -d`), "
                     "либо задайте KNOWLEDGE_URL.",
            ) from exc
        except httpx.TimeoutException as exc:
            raise KnowledgeError(f"Таймаут запроса {method} {path}.") from exc
        if response.status_code >= 400:
            try:
                body = response.json()
                raise KnowledgeError(body.get("error") or str(body), body.get("hint", ""))
            except ValueError:
                raise KnowledgeError(
                    f"HTTP {response.status_code} на {method} {path}: {response.text[:300]}"
                ) from None
        if response.headers.get("content-type", "").startswith("application/json"):
            return response.json()
        return response.text

    def stream(self, path: str, payload: dict[str, Any]) -> Iterator[dict[str, Any]]:
        """SSE-поток событий (ask, generators)."""
        try:
            with self._http.stream("POST", path, json=payload) as response:
                if response.status_code >= 400:
                    response.read()
                    body = response.json()
                    raise KnowledgeError(body.get("error", ""), body.get("hint", ""))
                for line in response.iter_lines():
                    if line.startswith("data: "):
                        yield json.loads(line[6:])
        except httpx.ConnectError as exc:
            raise KnowledgeError(
                f"Backend knowledge недоступен по адресу {self.base_url}.",
                hint="Поднимите его: `make up`, либо задайте KNOWLEDGE_URL.",
            ) from exc

    # ── API ──────────────────────────────────────────────────────────

    def health(self) -> dict:
        return self.request("GET", "/api/health")

    def collections(self) -> list[dict]:
        return self.request("GET", "/api/collections")

    def documents(self, collection: str | None = None) -> list[dict]:
        params = {"collection": collection} if collection else {}
        return self.request("GET", "/api/documents", params=params)

    def upload(self, files: list[tuple[str, bytes]], collection: str) -> dict:
        multipart = [("files", (name, content)) for name, content in files]
        return self.request("POST", "/api/documents", files=multipart,
                            data={"collection": collection})

    def start_index(self, doc_ids: list[str] | None = None, force: bool = False) -> str:
        body = {"doc_ids": doc_ids, "all": doc_ids is None, "force": force}
        return self.request("POST", "/api/index", json=body)["task_id"]

    def index_progress(self, task_id: str) -> dict:
        return self.request("GET", f"/api/index/{task_id}")

    def search(self, query: str, **params: Any) -> dict:
        filters = {"collection": params.pop("collection", None)}
        return self.request("POST", "/api/search",
                            json={"query": query, "filters": filters, **params})

    def ask(self, question: str, collection: str | None = None, **params: Any) -> dict:
        body = {"question": question, "collection": collection, "stream": False,
                "session_id": params.pop("session_id", "cli"), **params}
        return self.request("POST", "/api/ask", json=body)

    def chunk(self, chunk_id: str) -> dict:
        return self.request("GET", f"/api/chunks/{chunk_id}")

    def trace(self, trace_id: str) -> dict:
        return self.request("GET", f"/api/traces/{trace_id}")

    def traces(self, limit: int = 20) -> list[dict]:
        return self.request("GET", "/api/traces", params={"limit": limit})

    def eval_datasets(self) -> list[str]:
        return self.request("GET", "/api/eval/datasets")

    def run_eval(self, **body: Any) -> dict:
        return self.request("POST", "/api/eval/run", json=body)

    def eval_markdown(self, run_id: str) -> str:
        return self.request("GET", f"/api/eval/reports/{run_id}/export")

    def generators(self) -> list[dict]:
        return self.request("GET", "/api/generators")

    def generate(self, gen_id: str, **body: Any) -> dict:
        return self.request("POST", f"/api/generators/{gen_id}/run",
                            json={**body, "stream": False})


def iter_documents(root: Path) -> Iterator[tuple[str, Path]]:
    """(имя для backend, путь) для всех поддерживаемых файлов каталога.

    Имя - путь относительно root через "/": так в трейсах и ссылках видно,
    из какого подкаталога документ (confluence_pages/payments.html).
    """
    if root.is_file():
        yield root.name, root
        return
    for path in sorted(root.rglob("*")):
        if not path.is_file() or any(part in IGNORED_DIRS for part in path.parts):
            continue
        if path.name.startswith("."):
            continue
        if path.suffix.lstrip(".").lower() in SUPPORTED_EXTENSIONS:
            yield path.relative_to(root).as_posix(), path
