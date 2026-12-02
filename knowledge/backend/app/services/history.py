"""HistoryService — история диалогов.

Хранит вопросы и ответы по сессиям, отдаёт последние сообщения
для режима «учитывать историю» и умеет экспортировать диалог в Markdown.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from backend.app.models.db import Database


class HistoryService:
    def __init__(self, db: Database):
        self.db = db

    def add_exchange(
        self,
        session_id: str,
        question: str,
        answer: str,
        citations: list[dict[str, Any]] | None = None,
        trace_id: str | None = None,
    ) -> None:
        """Записать пару «вопрос — ответ»."""
        self.db.add_history_message(
            {"id": uuid.uuid4().hex, "session_id": session_id,
             "role": "user", "content": question}
        )
        self.db.add_history_message(
            {"id": uuid.uuid4().hex, "session_id": session_id,
             "role": "assistant", "content": answer,
             "citations": citations or [], "trace_id": trace_id}
        )

    def get_messages(self, session_id: str, limit: int = 100) -> list[dict[str, Any]]:
        messages = self.db.get_history(session_id, limit)
        for message in messages:
            message["citations"] = json.loads(message.pop("citations_json") or "[]")
        return messages

    def recent_dialogue(self, session_id: str, max_messages: int) -> list[dict[str, str]]:
        """Последние сообщения в формате messages для LLM."""
        if max_messages <= 0:
            return []
        messages = self.db.get_history(session_id, max_messages)
        return [{"role": m["role"], "content": m["content"]} for m in messages]

    def list_sessions(self) -> list[str]:
        return self.db.list_sessions()

    def clear(self, session_id: str | None = None) -> None:
        self.db.delete_history(session_id)

    def export_markdown(self, session_id: str) -> str:
        """Экспорт диалога в Markdown-файл."""
        lines = [f"# Диалог «{session_id}» - Workbench Knowledge", ""]
        for message in self.get_messages(session_id):
            author = "🙋 Вопрос" if message["role"] == "user" else "🤖 Ответ"
            lines.append(f"### {author}")
            lines.append(message["content"])
            citations = message.get("citations") or []
            if citations:
                lines.append("")
                lines.append("Источники:")
                for citation in citations:
                    page = f", стр. {citation['page']}" if citation.get("page") else ""
                    lines.append(f"- [{citation['number']}] {citation['filename']}{page}")
            lines.append("")
        return "\n".join(lines)
