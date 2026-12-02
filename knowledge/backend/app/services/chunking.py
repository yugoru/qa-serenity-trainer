"""ChunkService — нарезка документов на чанки.

Чанк — это кусок текста, который целиком попадает в поиск и в контекст LLM.
Размер чанка — главная «крутилка» RAG: слишком мелкие чанки теряют контекст,
слишком крупные — разбавляют смысл и съедают бюджет промпта.

Стратегии:
- рекурсивная (по умолчанию): режем по абзацам, потом по предложениям,
  потом по словам — пока кусок не влезет в chunk_size;
- markdown: сначала по заголовкам (в метаданные пишется heading_path),
  внутри раздела — рекурсивно;
- код: по строкам, окнами по code_chunk_lines строк с перекрытием;
- атомарные блоки (endpoint OpenAPI, задача Jira) не режутся вовсе.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from backend.app.core.settings import ChunkingSettings
from backend.app.services.loaders.base import Block, ParsedDocument

# Порядок разделителей: от крупных смысловых границ к мелким.
SEPARATORS = ["\n\n", "\n", ". ", " "]


def text_sha256(text: str) -> str:
    """Хэш текста чанка — основа инкрементальной индексации."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def split_text_recursive(text: str, chunk_size: int, chunk_overlap: int) -> list[str]:
    """Рекурсивное разбиение текста на куски не длиннее chunk_size.

    Идея: пробуем разрезать по самому «крупному» разделителю (пустая строка
    между абзацами); если кусок всё ещё велик — режем его разделителем
    помельче (перенос строки, конец предложения, пробел).
    Потом склеиваем соседние мелкие куски обратно, пока влезают в chunk_size,
    добавляя перекрытие (хвост предыдущего чанка) для связности.
    """
    text = text.strip()
    if not text:
        return []
    if len(text) <= chunk_size:
        return [text]

    pieces = _split_into_pieces(text, chunk_size, SEPARATORS)
    return _merge_pieces(pieces, chunk_size, chunk_overlap)


def _split_into_pieces(text: str, chunk_size: int, separators: list[str]) -> list[str]:
    """Разрезать текст на куски не длиннее chunk_size (без склейки)."""
    if len(text) <= chunk_size:
        return [text]
    if not separators:
        # Разделители кончились — режем жёстко по длине (крайний случай:
        # очень длинное «слово» вроде URL или base64)
        return [text[i : i + chunk_size] for i in range(0, len(text), chunk_size)]

    separator, rest = separators[0], separators[1:]
    parts = text.split(separator)
    if len(parts) == 1:
        # Этого разделителя в тексте нет — пробуем следующий
        return _split_into_pieces(text, chunk_size, rest)

    pieces: list[str] = []
    for i, part in enumerate(parts):
        # Возвращаем разделитель на место (кроме последнего куска),
        # чтобы текст чанков читался естественно
        restored = part + separator if i < len(parts) - 1 else part
        if len(restored) <= chunk_size:
            if restored.strip():
                pieces.append(restored)
        else:
            pieces.extend(_split_into_pieces(restored, chunk_size, rest))
    return pieces


def _merge_pieces(pieces: list[str], chunk_size: int, chunk_overlap: int) -> list[str]:
    """Склеить мелкие куски в чанки размером до chunk_size с перекрытием."""
    chunks: list[str] = []
    current = ""
    for piece in pieces:
        if current and len(current) + len(piece) > chunk_size:
            chunks.append(current.strip())
            # Перекрытие: новый чанк начинается с хвоста предыдущего,
            # чтобы мысль, разрезанная границей, попала в оба чанка
            overlap_tail = current[-chunk_overlap:] if chunk_overlap > 0 else ""
            current = overlap_tail.lstrip() + piece if overlap_tail else piece
        else:
            current += piece
    if current.strip():
        chunks.append(current.strip())
    return chunks


def split_markdown_by_headings(text: str) -> list[tuple[str, str]]:
    """Разбить markdown по заголовкам.

    Возвращает список (heading_path, текст_раздела), где heading_path —
    цепочка заголовков вида «Установка > Docker».
    """
    heading_re = re.compile(r"^(#{1,6})\s+(.+)$")
    sections: list[tuple[str, str]] = []
    stack: list[tuple[int, str]] = []  # (уровень, заголовок)
    current_lines: list[str] = []

    def flush() -> None:
        body = "\n".join(current_lines).strip()
        if body:
            path = " > ".join(title for _, title in stack)
            sections.append((path, body))
        current_lines.clear()

    for line in text.splitlines():
        match = heading_re.match(line)
        if match:
            flush()
            level = len(match.group(1))
            title = match.group(2).strip()
            # Убираем из стека заголовки того же или более глубокого уровня
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
        else:
            current_lines.append(line)
    flush()
    return sections


def split_code_by_lines(text: str, chunk_lines: int, overlap_lines: int) -> list[str]:
    """Нарезать код окнами по строкам с перекрытием."""
    lines = text.splitlines()
    if not lines:
        return []
    if len(lines) <= chunk_lines:
        return [text]
    chunks = []
    step = max(1, chunk_lines - overlap_lines)
    for start in range(0, len(lines), step):
        window = lines[start : start + chunk_lines]
        chunk = "\n".join(window).strip()
        if chunk:
            chunks.append(chunk)
        if start + chunk_lines >= len(lines):
            break
    return chunks


class ChunkService:
    """Превращает ParsedDocument в список чанков-словарей для записи в БД."""

    def split(
        self,
        parsed: ParsedDocument,
        settings: ChunkingSettings,
        filetype: str,
    ) -> list[dict[str, Any]]:
        """Нарезать блоки документа на чанки.

        Возвращает список словарей без id и doc_id — их присвоит
        IngestionService (id чанка = «doc_id:порядковый_номер»).
        """
        drafts: list[dict[str, Any]] = []
        for block in parsed.blocks:
            drafts.extend(self._split_block(block, settings, filetype))

        # Присваиваем сквозные номера и хэши
        for index, draft in enumerate(drafts):
            draft["chunk_index"] = index
            draft["sha256"] = text_sha256(draft["text"])
        return drafts

    def _split_block(
        self, block: Block, settings: ChunkingSettings, filetype: str
    ) -> list[dict[str, Any]]:
        if block.is_atomic:
            return [self._draft(block, block.text)]

        if block.language:  # код режем по строкам
            texts = split_code_by_lines(
                block.text, settings.code_chunk_lines, settings.code_overlap_lines
            )
            return [self._draft(block, t) for t in texts]

        if filetype == "md" and block.heading_path is None:
            # Markdown: сначала по заголовкам, внутри раздела — рекурсивно
            drafts = []
            for heading_path, body in split_markdown_by_headings(block.text):
                for t in split_text_recursive(body, settings.chunk_size, settings.chunk_overlap):
                    draft = self._draft(block, t)
                    draft["heading_path"] = heading_path or None
                    drafts.append(draft)
            if drafts:
                return drafts
            # В файле нет заголовков — падаем в обычную рекурсивную нарезку

        texts = split_text_recursive(block.text, settings.chunk_size, settings.chunk_overlap)
        return [self._draft(block, t) for t in texts]

    @staticmethod
    def _draft(block: Block, text: str) -> dict[str, Any]:
        return {
            "text": text,
            "page": block.page,
            "heading_path": block.heading_path,
            "issue_key": block.issue_key,
            "path": block.path,
            "language": block.language,
            "metadata": dict(block.metadata),
        }
