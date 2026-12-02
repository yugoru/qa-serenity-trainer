"""Лоадер CSV-экспорта из Jira.

Правило: 1 задача (issue) = 1 атомарный чанк со всеми полями и комментариями.
Ключ задачи (PROJ-123) попадает в метаданные — по нему работают фильтры
и видно источник в цитатах.

Маппинг колонок гибкий: ищем колонки по списку синонимов без учёта регистра,
потому что реальные экспорты Jira отличаются от инсталляции к инсталляции.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

from backend.app.services.loaders.base import Block, ParsedDocument
from backend.app.services.loaders.text_loader import read_text_safely

# Поле → возможные названия колонок в CSV (первое найденное побеждает)
COLUMN_SYNONYMS: dict[str, list[str]] = {
    "issue_key": ["issue key", "key", "ключ", "issue id"],
    "summary": ["summary", "тема", "заголовок", "title"],
    "description": ["description", "описание"],
    "status": ["status", "статус"],
    "priority": ["priority", "приоритет"],
    "issue_type": ["issue type", "type", "тип задачи", "тип"],
    "labels": ["labels", "метки"],
    "assignee": ["assignee", "исполнитель"],
    "reporter": ["reporter", "автор"],
}


def detect_jira_csv(text: str) -> bool:
    """Похож ли CSV на экспорт из Jira? (есть колонки Issue key и Summary)"""
    try:
        reader = csv.reader(io.StringIO(text))
        header = [cell.strip().lower() for cell in next(reader)]
    except (StopIteration, csv.Error):
        return False
    has_key = any(name in header for name in COLUMN_SYNONYMS["issue_key"])
    has_summary = any(name in header for name in COLUMN_SYNONYMS["summary"])
    return has_key and has_summary


def _build_column_map(header: list[str]) -> dict[str, int]:
    """Найти индексы нужных колонок по синонимам."""
    normalized = [cell.strip().lower() for cell in header]
    mapping: dict[str, int] = {}
    for field, synonyms in COLUMN_SYNONYMS.items():
        for synonym in synonyms:
            if synonym in normalized:
                mapping[field] = normalized.index(synonym)
                break
    return mapping


def _comment_columns(header: list[str]) -> list[int]:
    """Колонки с комментариями: в экспорте Jira их несколько, все зовутся Comment."""
    return [
        i for i, cell in enumerate(header)
        if cell.strip().lower().startswith("comment")
    ]


class JiraCSVLoader:
    """CSV-экспорт Jira → атомарный чанк на каждую задачу."""

    def load(self, path: Path) -> ParsedDocument:
        text = read_text_safely(path)
        reader = csv.reader(io.StringIO(text))
        try:
            header = next(reader)
        except StopIteration:
            return ParsedDocument(blocks=[])

        columns = _build_column_map(header)
        comment_cols = _comment_columns(header)

        def cell(row: list[str], field: str) -> str:
            index = columns.get(field)
            if index is None or index >= len(row):
                return ""
            return row[index].strip()

        blocks: list[Block] = []
        for row in reader:
            if not any(cell.strip() for cell in row):
                continue
            issue_key = cell(row, "issue_key")
            summary = cell(row, "summary")

            lines = [f"{issue_key}: {summary}".strip(": ")]
            issue_type = cell(row, "issue_type")
            status = cell(row, "status")
            priority = cell(row, "priority")
            meta_parts = [p for p in (
                f"Тип: {issue_type}" if issue_type else "",
                f"Статус: {status}" if status else "",
                f"Приоритет: {priority}" if priority else "",
                f"Метки: {cell(row, 'labels')}" if cell(row, "labels") else "",
            ) if p]
            if meta_parts:
                lines.append(" | ".join(meta_parts))

            description = cell(row, "description")
            if description:
                lines.append(f"Описание: {description}")

            # Комментарии — важная часть: в них аналитики обсуждают edge cases
            comments = [
                row[i].strip() for i in comment_cols
                if i < len(row) and row[i].strip()
            ]
            for comment in comments:
                lines.append(f"Комментарий: {comment}")

            blocks.append(
                Block(
                    text="\n".join(lines),
                    issue_key=issue_key or None,
                    is_atomic=True,  # задача — неделимая единица смысла
                    metadata={"status": status, "issue_type": issue_type},
                )
            )
        return ParsedDocument(blocks=blocks)
