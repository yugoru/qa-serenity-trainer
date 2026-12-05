"""Клиент модели для триажа — ЛЮБОЙ OpenAI-совместимый провайдер.

Провайдер-агностичен: провайдер, ключ и модель берутся из конфига
(analyzer/config.py: LLM_PROVIDER, LLM_MODEL, LLM_MODEL_HARD, ключи
провайдеров) — DeepSeek, OpenAI, OpenRouter, Ollama, LM Studio, vLLM —
без правки кода. Пресеты — в .env.example в корне репозитория.

Разделение труда: этот модуль отвечает за *общение с моделью* и за то,
чтобы ответ был валидным `Verdict`. Смысловые решения (категория, причина,
улики) принимает модель; гарантию формата даёт наша Pydantic-валидация, а не API.

Особенности JSON-режима, которые здесь учтены:
- `response_format={"type": "json_object"}` гарантирует синтаксис JSON,
  но не нашу схему → обязательна `Verdict.model_validate_json`;
- промпт обязан содержать слово «JSON» и пример структуры (см. prompt.md);
- контент иногда приходит пустым → считаем это ошибкой и перегенерируем;
- при `finish_reason == "length"` JSON обрезан → повторяем с большим лимитом.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

import requests
from pydantic import ValidationError

from analyzer.config import LLMConfig, providers
from analyzer.schema import Category, Verdict

# Планка confidence, ниже которой типовая модель считается неуверенной
# и (при --escalate) вопрос переадресуется «умной» модели.
ESCALATE_CONFIDENCE = 0.6


class LLMError(RuntimeError):
    """Ошибка общения с моделью: сеть, неверная модель, пустой/битый ответ."""


class ModelOutputError(LLMError):
    """Модель ответила, но не дала цельный JSON (пусто или обрезано)."""


@dataclass
class Usage:
    """Токены и причина остановки одного вызова модели."""

    model: str
    prompt_tokens: int
    completion_tokens: int
    finish_reason: str

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass
class TriageResult:
    """Вердикт + метаданные вызова (какой моделью, сколько токенов, эскалация)."""

    verdict: Verdict
    usages: list[Usage]
    escalated: bool = False
    fallback: bool = False  # вердикт-заглушка: модель не дала ответ по схеме

    @property
    def total_tokens(self) -> int:
        return sum(u.total_tokens for u in self.usages)


class LLMClient:
    """Тонкая обёртка над chat/completions с валидацией и ретраями."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        model_hard: str | None,
        prompt: str,
        max_tokens: int = 1800,
        timeout: int = 120,
        reasoning_effort: str = "",
        connection: Any = None,
    ) -> None:
        self.reasoning_effort = reasoning_effort
        # Подключение из реестра провайдеров: заголовки (в т.ч. токен GigaChat), TLS
        self.connection = connection
        self._unsupported: set[str] = set()
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.model_hard = model_hard or model
        self.prompt = prompt
        self.max_tokens = max_tokens
        self.timeout = timeout

    @classmethod
    def from_config(cls, llm: LLMConfig, prompt: str) -> LLMClient:
        """Собрать клиента из конфига. Не хватает ключа или настройки - понятная ошибка."""
        connection = llm.connection
        if connection is not None and connection.missing:
            missing = ", ".join(connection.missing)
            raise LLMError(
                f"Для провайдера {llm.provider} не хватает в .env: {missing}. "
                "Список провайдеров и переменных - .env.example; проверка подключения - "
                "make llm-check. Без ключа работает LLM_PROVIDER=ollama."
            )
        if not llm.base_url:
            raise LLMError("Не задан LLM_BASE_URL для провайдера custom.")
        return cls(
            base_url=llm.base_url,
            api_key=llm.api_key or "not-needed",
            model=llm.model,
            model_hard=llm.model_hard,
            prompt=prompt,
            max_tokens=llm.max_tokens,
            timeout=llm.timeout,
            reasoning_effort=llm.reasoning_effort,
            connection=connection,
        )

    # --------------------------------------------------------------------- #
    # Низкий уровень: один HTTP-вызов chat/completions                      #
    # --------------------------------------------------------------------- #
    def _headers(self) -> dict[str, str]:
        if self.connection is None:
            return {"Authorization": f"Bearer {self.api_key}"}
        try:
            return self.connection.auth_headers()
        except ValueError as err:  # ProviderError: например, GigaChat не выдал токен
            raise LLMError(str(err)) from err

    def _post(self, payload: dict) -> requests.Response:
        verify = True if self.connection is None else self.connection.verify
        try:
            return requests.post(
                f"{self.base_url}/chat/completions",
                headers=self._headers(),
                json=payload,
                timeout=self.timeout,
                verify=verify,
            )
        except requests.exceptions.SSLError as err:
            raise LLMError(
                f"Ошибка сертификата при обращении к {self.base_url}: {err}. Для GigaChat "
                "укажите сертификат НУЦ Минцифры в GIGACHAT_CA_BUNDLE."
            ) from err
        except requests.RequestException as err:
            raise LLMError(
                f"Сеть недоступна при обращении к {self.base_url}: {err}"
            ) from err

    def _chat(self, model: str, context: str, max_tokens: int) -> tuple[str, Usage]:
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": self.prompt},
                {"role": "user", "content": context},
            ],
            "temperature": 0,  # триаж, не творчество
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},  # гарантирует синтаксис JSON
        }
        if self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort
        for name in self._unsupported:
            if name == "max_tokens" and "max_tokens" in payload:
                payload["max_completion_tokens"] = payload.pop("max_tokens")
            else:
                payload.pop(name, None)
        for _ in range(5):  # провайдер не знает параметр -> повтор без него
            resp = self._post(payload)
            if resp.status_code < 400:
                break
            dropped = providers.drop_unsupported(payload, resp.status_code, resp.text)
            if not dropped:
                break
            self._unsupported.add(dropped)

        if resp.status_code >= 400:
            # Частый случай — неверный id модели: подсказываем, где чинить.
            hint = ""
            low = resp.text.lower()
            if "context length" in low or "context_length" in low or "too long" in low:
                hint = (
                    "\nПромпт не помещается в окно модели. Уменьшите TRIAGE_CONTEXT_CHARS "
                    "(по умолчанию 12000), запустите с --no-enrich или увеличьте окно "
                    "(Ollama: OLLAMA_CONTEXT_LENGTH=16384 для сервера)."
                )
            elif resp.status_code in (400, 404) and "model" in low:
                hint = (
                    f"\nПохоже, модель '{model}' недоступна на {self.base_url}. "
                    "Проверьте LLM_MODEL/LLM_MODEL_HARD в .env — актуальные id "
                    "смотрите в документации провайдера."
                )
            raise LLMError(f"{resp.status_code} от модели: {resp.text[:300]}{hint}")

        try:
            body = resp.json()
            choice = body["choices"][0]
        except (ValueError, KeyError, IndexError) as err:
            # 200 OK, но тело — не ожидаемый chat-ответ (ошибка провайдера, HTML шлюза…)
            raise LLMError(
                f"Неожиданный ответ модели (нет choices): {resp.text[:300]}"
            ) from err
        content = choice.get("message", {}).get("content") or ""
        raw_usage = body.get("usage", {})
        usage = Usage(
            model=model,
            prompt_tokens=raw_usage.get("prompt_tokens", 0),
            completion_tokens=raw_usage.get("completion_tokens", 0),
            finish_reason=choice.get("finish_reason", "stop"),
        )
        return content, usage

    def _generate_json(self, model: str, context: str) -> tuple[str, Usage]:
        """Получить непустой, необрезанный JSON. Ретраит пустоту и обрезку."""
        max_tokens = self.max_tokens
        for attempt in range(3):  # noqa: B007 - номер попытки нужен в сообщении ниже
            content, usage = self._chat(model, context, max_tokens)

            if not content.strip():
                # Известная особенность JSON-режима DeepSeek: пустой content.
                context += "\n\nОтвет пришёл пустым. Верни непустой JSON по схеме."
                continue

            if usage.finish_reason == "length":
                # JSON обрезан по лимиту — перегенерируем с большим окном.
                max_tokens = min(max_tokens * 2, 8000)
                continue

            return content, usage

        raise ModelOutputError(
            f"Модель {model} не вернула цельный JSON за {attempt + 1} попытки "
            f"(последняя причина остановки: {usage.finish_reason})."
        )

    @staticmethod
    def _parse(content: str) -> Verdict:
        """Снять возможную markdown-обёртку и провалидировать по схеме."""
        cleaned = re.sub(r"^```(?:json)?|```$", "", content.strip(), flags=re.M).strip()
        return Verdict.model_validate_json(cleaned)

    # --------------------------------------------------------------------- #
    # Высокий уровень: вердикт с валидацией, ретраем и эскалацией            #
    # --------------------------------------------------------------------- #
    def _ask(self, model: str, context: str) -> tuple[Verdict, list[Usage], bool]:
        """Один диагноз выбранной моделью. Одна повторная попытка на брак схемы.

        Если и повтор не дал вердикт по схеме (или JSON обрезан/пуст), падение
        получает вердикт-заглушку needs_human с объяснением, а прогон идёт дальше.
        Сетевые ошибки и отказы провайдера (LLMError) по-прежнему прерывают прогон.
        """
        usages: list[Usage] = []
        try:
            content, usage = self._generate_json(model, context)
            usages.append(usage)
            try:
                return self._parse(content), usages, False
            except (ValidationError, json.JSONDecodeError, ValueError) as err:
                # Показываем модели её ошибку и просим строгий JSON — вторая попытка.
                retry_context = (
                    f"{context}\n\nПрошлый ответ не прошёл валидацию схемы:\n{err}\n"
                    "Верни СТРОГО валидный JSON ровно по схеме, без markdown и комментариев."
                )
                content2, usage2 = self._generate_json(model, retry_context)
                usages.append(usage2)
                try:
                    return self._parse(content2), usages, False
                except (ValidationError, json.JSONDecodeError, ValueError) as err2:
                    return fallback_verdict(context, model, _short_error(err2)), usages, True
        except ModelOutputError as err:
            return fallback_verdict(context, model, str(err)), usages, True

    def triage(self, context: str, *, escalate: bool = False) -> TriageResult:
        """Поставить диагноз падению.

        При ``escalate=True`` спорный случай (needs_human или низкая confidence)
        переспрашивается «умной» моделью — двухмодельная схема из ТЗ.
        """
        verdict, usages, fallback = self._ask(self.model, context)

        disputable = verdict.needs_human or verdict.confidence < ESCALATE_CONFIDENCE
        if escalate and disputable and self.model_hard != self.model:
            hard_verdict, hard_usages, hard_fallback = self._ask(self.model_hard, context)
            return TriageResult(hard_verdict, usages + hard_usages, escalated=True,
                                fallback=hard_fallback)

        return TriageResult(verdict, usages, fallback=fallback)


def _short_error(err: Exception) -> str:
    return " ".join(str(err).split())[:300]


def fallback_verdict(context: str, model: str, reason: str) -> Verdict:
    """Вердикт-заглушка, когда модель не дала ответ по схеме.

    Категория условная (код_автотеста) с нулевой уверенностью и needs_human:
    такое падение разбирает человек, в черновики багов оно не попадает,
    в кэш не пишется - при следующем запуске модель спросят снова.
    """
    match = re.search(r"^## Тест: (.+)$", context, re.M)
    return Verdict(
        test=match.group(1).strip() if match else "?",
        category=Category.TEST_CODE,
        confidence=0.0,
        root_cause=f"Вердикт не получен: модель {model} не вернула ответ по схеме.",
        evidence=f"Ошибка разбора ответа модели: {reason}",
        suggested_action="Разобрать вручную или повторить триаж моделью побольше "
                         "(--escalate, LLM_MODEL_HARD); проверить окно контекста модели.",
        needs_human=True,
    )
