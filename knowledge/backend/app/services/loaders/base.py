"""Базовые типы для лоадеров.

Лоадер — это «переводчик» из формата файла в общий вид: список блоков
текста с метаданными. Дальше блоки нарезает ChunkService, и весь
остальной конвейер уже не знает, из какого формата пришёл текст.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol


@dataclass
class Block:
    """Один смысловой блок текста из документа."""

    text: str
    page: int | None = None
    heading_path: str | None = None  # «Раздел > Подраздел» для markdown/confluence
    issue_key: str | None = None     # ключ задачи для Jira
    path: str | None = None          # путь файла в репозитории для кода
    language: str | None = None      # язык программирования для кода
    # Атомарный блок нельзя резать на части: один endpoint OpenAPI
    # или одна Jira-задача остаются целым чанком.
    is_atomic: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParsedDocument:
    """Результат работы лоадера."""

    blocks: list[Block]
    num_pages: int | None = None
    ocr_used: bool = False


class Loader(Protocol):
    """Интерфейс лоадера: путь к файлу → ParsedDocument."""

    def load(self, path: Path) -> ParsedDocument: ...
