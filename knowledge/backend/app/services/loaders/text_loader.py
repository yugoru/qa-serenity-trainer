"""Лоадер простых текстовых форматов: txt, md, csv, json, yaml, xml и код.

Ничего не парсит — просто читает текст. Структуру (markdown-заголовки,
нарезку кода по строкам) дальше обрабатывает ChunkService.
"""

from __future__ import annotations

from pathlib import Path

from backend.app.services.loaders.base import Block, ParsedDocument

# Расширение → язык программирования (для метаданных чанков кода)
EXTENSION_TO_LANGUAGE = {
    "py": "python", "js": "javascript", "ts": "typescript", "tsx": "typescript",
    "jsx": "javascript", "java": "java", "cs": "csharp", "go": "go", "kt": "kotlin",
    "rb": "ruby", "php": "php", "rs": "rust", "swift": "swift", "sql": "sql",
    "sh": "shell", "yml": "yaml", "yaml": "yaml", "toml": "toml", "json": "json",
}


def read_text_safely(path: Path) -> str:
    """Прочитать файл, не падая на нестандартных кодировках."""
    data = path.read_bytes()
    for encoding in ("utf-8", "cp1251"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


class TextLoader:
    """Обычный текстовый файл → один блок с полным текстом."""

    def load(self, path: Path) -> ParsedDocument:
        text = read_text_safely(path)
        return ParsedDocument(blocks=[Block(text=text)])


class CodeLoader:
    """Файл с кодом → блок с указанием языка и пути.

    relative_path — путь файла внутри репозитория (из zip-архива),
    он попадёт в метаданные чанков.
    """

    def __init__(self, relative_path: str | None = None):
        self.relative_path = relative_path

    def load(self, path: Path) -> ParsedDocument:
        text = read_text_safely(path)
        extension = path.suffix.lstrip(".").lower()
        block = Block(
            text=text,
            path=self.relative_path or path.name,
            language=EXTENSION_TO_LANGUAGE.get(extension, extension),
        )
        return ParsedDocument(blocks=[block])
