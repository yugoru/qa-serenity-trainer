"""FakeTriageClient - детерминированная "модель" для тестов и демо без ключа.

LLM_PROVIDER=fake: вердикт ставится простыми правилами по пакету контекста,
без сети. Нужен, чтобы проверять конвейер (parse -> enrich -> group ->
export, кэш, сравнение прогонов) в CI и офлайн. Качество вердиктов -
заведомо примитивное, для настоящего разбора используйте модель.
"""

from __future__ import annotations

import re

from analyzer.llm import TriageResult, Usage
from analyzer.schema import Category, Verdict


def _section(context: str, title: str) -> str:
    match = re.search(rf"^## {title}:?\s*(.*?)(?=^## |\Z)", context, re.M | re.S)
    return match.group(1).strip() if match else ""


class FakeTriageClient:
    model = "fake-triage"
    model_hard = "fake-triage"

    def __init__(self) -> None:
        self.calls: list[str] = []

    def triage(self, context: str, *, escalate: bool = False) -> TriageResult:
        self.calls.append(context)
        test = _section(context, "Тест").splitlines()[0] if _section(context, "Тест") else "?"
        kind = _section(context, "Тип")
        message = _section(context, "Сообщение")
        blob = context.lower()
        first_line = (message.splitlines() or [""])[0][:200]

        if "в этом же прогоне тест проходил" in blob:
            category, confidence, action = Category.FLAKY, 0.7, "Карантин и разбор нестабильности."
        elif re.search(r"connection(error| refused)|connectexception|max retries|"
                       r"name or service|timed out|timeout|502 bad gateway|503", blob):
            category, confidence = Category.INFRASTRUCTURE, 0.6
            action = "Проверить доступность стенда и сеть, затем перезапустить прогон."
        elif "conftest" in blob or "@beforeeach" in blob or "@beforeall" in blob \
                or "@beforemethod" in blob or (kind.startswith("error") and "fixture" in blob):
            category, confidence = Category.TOOLING, 0.6
            action = "Починить общую фикстуру/обвязку."
        elif "## контракт из openapi" in blob and "assert" in blob:
            category, confidence = Category.PRODUCT, 0.55
            action = "Сверить ответ с контрактом и завести баг, если расхождение подтвердится."
        else:
            category, confidence = Category.TEST_CODE, 0.5
            action = "Проверить ожидания и данные теста."
        needs_human = confidence < 0.6
        verdict = Verdict(
            test=test,
            category=category,
            confidence=confidence,
            root_cause=f"Падение: {first_line or 'без сообщения'}",
            evidence=first_line or kind or "нет данных",
            suggested_action=action,
            needs_human=needs_human,
            draft_bug_title=(f"{test.split('.')[-1]}: {first_line[:80]}"
                             if category is Category.PRODUCT else None),
        )
        usage = Usage(model=self.model, prompt_tokens=len(context) // 4,
                      completion_tokens=60, finish_reason="stop")
        return TriageResult(verdict, [usage])
