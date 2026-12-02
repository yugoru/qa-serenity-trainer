"""Автозагрузка документов при первом старте.

KNOWLEDGE_AUTOLOAD_DIR=/data/docs - если база пуста, все поддерживаемые файлы
каталога загружаются в коллекцию KNOWLEDGE_AUTOLOAD_COLLECTION (по умолчанию
"serenity") и запускается фоновая индексация. Имена документов - пути
относительно каталога (confluence_pages/payments.html).

В docker compose каталог по умолчанию - product-docs/ (пример Serenity);
для своего проекта задайте DOCS_DIR в .env. Если в базе уже есть документы,
новые файлы не грузятся (дальше - knowledge ingest или UI); доиндексируются
только документы, чью индексацию прервал перезапуск.
"""

from __future__ import annotations

import os
from pathlib import Path

from loguru import logger

from backend.app.core.constants import CODE_EXTENSIONS, SUPPORTED_EXTENSIONS

IGNORED = {".git", "node_modules", ".venv", "__pycache__"}


def autoload(container) -> str | None:
    """Загрузить каталог в пустую базу. Возвращает task_id индексации или None."""
    directory = os.getenv("KNOWLEDGE_AUTOLOAD_DIR", "").strip()
    if not directory:
        return None
    root = Path(directory)
    if not root.is_dir():
        logger.warning("KNOWLEDGE_AUTOLOAD_DIR={} не найден - автозагрузка пропущена", root)
        return None
    if container.db.counts()["documents"] > 0:
        # База уже заполнена. Если прошлую индексацию прервал перезапуск -
        # доиндексировать то, что осталось в статусе "uploaded"
        pending = [d["id"] for d in container.db.list_documents() if d["status"] == "uploaded"]
        if pending:
            logger.info("Автозагрузка: доиндексация {} документов", len(pending))
            return container.ingestion.start(pending)
        return None
    allowed = SUPPORTED_EXTENSIONS | CODE_EXTENSIONS
    files = [
        (path.relative_to(root).as_posix(), path.read_bytes())
        for path in sorted(root.rglob("*"))
        if path.is_file() and not path.name.startswith(".")
        and not (IGNORED & set(path.parts))
        and path.suffix.lstrip(".").lower() in allowed
    ]
    if not files:
        return None
    collection = os.getenv("KNOWLEDGE_AUTOLOAD_COLLECTION", "serenity")
    result = container.documents.save_uploads(files, collection)
    for error in result["errors"]:
        logger.warning("Автозагрузка: {} - {}", error["filename"], error["error"])
    task_id = container.ingestion.start(None)
    logger.info("Автозагрузка: {} файлов из {} в коллекцию «{}», индексация {}",
                len(files), root, collection, task_id)
    return task_id
