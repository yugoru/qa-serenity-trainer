"""MCP-сервер базы знаний: поиск и чтение документов проекта для агентов.

Инструменты (только чтение):
- search_docs(query, top_k, collection, mode) - гибридный поиск чанков;
- get_chunk(chunk_id) - полный текст чанка с метаданными;
- list_collections() - коллекции и объём индекса.

Сервер - тонкая обёртка над REST API backend (KNOWLEDGE_URL), поэтому
запускается на хосте без ML-зависимостей. Транспорты:

    knowledge-mcp                                   # stdio (по умолчанию)
    knowledge-mcp --transport http --port 8765      # Streamable HTTP, /mcp

Реализация - официальный Python SDK MCP (пакет mcp 2.x, MCPServer). Версия
протокола согласуется с клиентом: клиентам с рукопожатием initialize (Claude Code,
Cursor, MCP Inspector) - 2025-11-25, клиентам с server/discover - 2026-07-28.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
from typing import Any

from mcp.server import MCPServer

from knowledge_cli.client import KnowledgeClient, KnowledgeError

INSTRUCTIONS = (
    "База знаний проекта: требования, OpenAPI, выгрузки Jira и Confluence, "
    "release notes. Ищите через search_docs, полный текст фрагмента - get_chunk. "
    "В ответе ссылайтесь на source_path и chunk_id."
)

try:
    from importlib.metadata import version as _version

    SERVER_VERSION = _version("workbench-knowledge")
except Exception:  # запуск из исходников без установки пакета
    SERVER_VERSION = "1.0.0"

mcp = MCPServer("workbench-knowledge", version=SERVER_VERSION, instructions=INSTRUCTIONS)
_client: KnowledgeClient | None = None


def client() -> KnowledgeClient:
    global _client
    if _client is None:
        _client = KnowledgeClient(timeout=120.0)
    return _client


def _hit(hit: dict[str, Any], max_chars: int | None = None) -> dict[str, Any]:
    text = hit["text"]
    if max_chars and len(text) > max_chars:
        text = text[:max_chars] + "..."
    return {
        "chunk_id": hit["chunk_id"],
        "source_path": hit.get("source_path") or hit["filename"],
        "collection": hit["collection"],
        "source_type": hit["source_type"],
        "heading_path": hit.get("heading_path"),
        "issue_key": hit.get("issue_key"),
        "page": hit.get("page"),
        "score": round(float(hit["score"]), 4),
        "text": text,
    }


async def _call(func, *args, **kwargs):
    try:
        return await asyncio.to_thread(func, *args, **kwargs)
    except KnowledgeError as exc:
        raise RuntimeError(str(exc)) from exc


@mcp.tool()
async def search_docs(
    query: str, top_k: int = 5, collection: str | None = None, mode: str = "hybrid"
) -> dict[str, Any]:
    """Найти фрагменты документов проекта по запросу.

    query - вопрос или ключевые слова (идентификаторы вида BR-6, SHOP-101 тоже
    ищутся); top_k - сколько фрагментов вернуть (1-20); collection - ограничить
    коллекцией (список - list_collections); mode - hybrid | vector | bm25.
    Возвращает фрагменты с chunk_id, путём документа и score.
    """
    if mode not in ("hybrid", "vector", "bm25"):
        raise ValueError("mode: hybrid | vector | bm25")
    result = await _call(client().search, query, top_k=max(1, min(top_k, 20)),
                         mode=mode, collection=collection)
    return {
        "query": query,
        "trace_id": result["trace_id"],
        "results": [_hit(h, max_chars=1500) for h in result["results"]],
    }


@mcp.tool()
async def get_chunk(chunk_id: str) -> dict[str, Any]:
    """Полный текст фрагмента по chunk_id (из результатов search_docs)."""
    return _hit(await _call(client().chunk, chunk_id))


@mcp.tool()
async def list_collections() -> dict[str, Any]:
    """Коллекции базы знаний: имя, число документов и чанков."""
    collections = await _call(client().collections)
    return {"collections": collections}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="knowledge-mcp",
                                     description="MCP-сервер базы знаний (поиск и чтение)")
    parser.add_argument("--transport", choices=["stdio", "http"],
                        default=os.getenv("MCP_TRANSPORT", "stdio"))
    parser.add_argument("--host", default=os.getenv("MCP_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("MCP_PORT", "8765")))
    args = parser.parse_args(argv)
    # Запросы к backend не логируем построчно: в stdio-режиме stderr читает агент
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if args.transport == "stdio":
        mcp.run()
    else:
        # Без сессий и SSE-потоков: каждый вызов - обычный POST /mcp с JSON-ответом
        mcp.run(transport="streamable-http", host=args.host, port=args.port,
                stateless_http=True, json_response=True)


if __name__ == "__main__":
    main()
