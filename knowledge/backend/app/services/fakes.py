"""Фейковые реализации эмбеддера и LLM.

Зачем они нужны:
1. Тесты: CI не должен качать гигабайтные модели и требовать API-ключи.
   FakeEmbedder и FakeLLM детерминированы — тесты воспроизводимы.
2. Документация интерфейса: по фейкам видно, какой ИМЕННО интерфейс нужен
   конвейеру от эмбеддера и LLM — без деталей конкретных провайдеров.

FakeEmbedder строит вектор из хэшей слов: у текстов с общими словами
вектора похожи, поэтому «семантический» поиск на фейке ведёт себя
осмысленно (как лексический), и интеграционные тесты проверяют
весь конвейер честно.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import AsyncIterator
from typing import Any

from backend.app.core.constants import NOT_FOUND_PHRASE, QUERY_REWRITE_PROMPT

FAKE_EMBEDDING_DIM = 64


class FakeEmbedder:
    """Детерминированные хэш-вектора. Интерфейс совпадает с EmbeddingService."""

    model_name = "fake-hash-embedder"

    def embed_texts(self, texts: list[str], kind: str = "passage") -> list[list[float]]:
        """kind ("query"/"passage") здесь не влияет — а вот для e5-моделей
        в настоящем EmbeddingService он добавляет обязательные префиксы."""
        return [self._embed_one(text) for text in texts]

    @staticmethod
    def _embed_one(text: str) -> list[float]:
        vector = [0.0] * FAKE_EMBEDDING_DIM
        for token in re.findall(r"\w+", text.lower()):
            digest = hashlib.md5(token.encode("utf-8")).hexdigest()
            index = int(digest[:8], 16) % FAKE_EMBEDDING_DIM
            vector[index] += 1.0
        # Нормализация — чтобы косинусная близость работала как ожидается
        norm = sum(v * v for v in vector) ** 0.5
        if norm > 0:
            vector = [v / norm for v in vector]
        return vector


class FakeLLM:
    """Детерминированная «LLM» для тестов.

    Правила поведения:
    - запрос на переписывание вопроса (query rewriting) → вернуть вопрос как есть;
    - в промпте есть пронумерованные фрагменты и в каком-то из них
      встречаются слова вопроса → ответить по этому фрагменту со ссылкой [n];
    - иначе → ровно NOT_FOUND_PHRASE (честный отказ).

    Интерфейс совпадает с LLMService: generate() и generate_stream().
    """

    def __init__(self, canned_answers: dict[str, str] | None = None):
        # Можно подложить готовые ответы: {подстрока_вопроса: ответ}
        self.canned_answers = canned_answers or {}
        self.calls: list[list[dict[str, str]]] = []  # лог вызовов для проверок в тестах

    async def generate(
        self, messages: list[dict[str, str]], **overrides: Any
    ) -> tuple[str, dict[str, int]]:
        self.calls.append(messages)
        answer = self._answer(messages)
        usage = {
            "prompt_tokens": sum(len(m["content"]) // 4 for m in messages),
            "completion_tokens": len(answer) // 4,
        }
        return answer, usage

    async def generate_stream(
        self, messages: list[dict[str, str]], **overrides: Any
    ) -> AsyncIterator[tuple[str, Any]]:
        """События: ("token", str) ... ("usage", dict)."""
        answer, usage = await self.generate(messages, **overrides)
        for word in answer.split(" "):
            yield "token", word + " "
        yield "usage", usage

    async def list_models(self) -> list[str]:
        return ["fake"]

    # ── логика ответа ────────────────────────────────────────────────

    def _answer(self, messages: list[dict[str, str]]) -> str:
        full_prompt = "\n".join(m["content"] for m in messages)
        last_user = next(
            (m["content"] for m in reversed(messages) if m["role"] == "user"), ""
        )

        # Переписывание вопроса: вернуть последний вопрос без изменений
        if QUERY_REWRITE_PROMPT[:40] in full_prompt:
            question_match = re.search(r"Новый вопрос:\s*(.+)", last_user, re.DOTALL)
            return question_match.group(1).strip() if question_match else last_user.strip()

        for question_part, canned in self.canned_answers.items():
            if question_part.lower() in full_prompt.lower():
                return canned

        # Режим «без RAG»: в промпте нет фрагментов документов вовсе —
        # изображаем ответ «из головы модели»
        if "Фрагменты документов" not in full_prompt:
            return f"Отвечаю своими знаниями (без документов): {last_user[:120]}"

        # Ищем фрагменты вида "[1] ..." — только в части ДО строки "Вопрос:",
        # иначе слова вопроса «просочатся» в текст последнего фрагмента
        context_part = full_prompt.split("\nВопрос:")[0]
        fragments = re.findall(r"^\[(\d+)\][^\n]*\n(.*?)(?=\n\[\d+\]|\Z)",
                               context_part, re.DOTALL | re.MULTILINE)
        question_match = re.search(r"Вопрос:\s*(.+)", full_prompt)
        question = question_match.group(1) if question_match else last_user

        question_words = {
            w for w in re.findall(r"\w+", question.lower()) if len(w) >= 4
        }
        for number, fragment_text in fragments:
            fragment_words = set(re.findall(r"\w+", fragment_text.lower()))
            if question_words & fragment_words:
                first_sentence = fragment_text.strip().split("\n")[0][:200]
                return f"{first_sentence} [{number}]"

        return NOT_FOUND_PHRASE
