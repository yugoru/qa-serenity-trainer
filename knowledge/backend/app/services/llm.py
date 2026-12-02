"""LLMService — единый клиент для любого OpenAI-совместимого API.

Один и тот же код работает с OpenAI, DeepSeek, Ollama, LM Studio
и корпоративными прокси: меняются только base_url, api_key и имя модели
(см. пресеты в core/settings.py — LLM_PRESETS).

Ошибки провайдера переводятся в человеческие подсказки: пользователь
видит не «Connection refused», а «Ollama недоступен — выполните
docker compose --profile local-llm up».
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from typing import Any

from loguru import logger

from backend.app.core.errors import AppError
from backend.app.core.settings import (
    LLM_PRESETS,
    LLMSettings,
    Secrets,
    resolve_llm_connection,
)


USAGE_IN_STREAM = {"openai", "deepseek", "openrouter", "ollama"}


def estimate_tokens(text: str) -> int:
    """Грубая оценка числа токенов, когда провайдер не вернул usage."""
    return max(1, len(text) // 4)


class LLMService:
    """Асинхронный клиент LLM с переводом ошибок на человеческий язык."""

    def __init__(self, settings: LLMSettings, secrets: Secrets):
        self.settings = settings
        self.base_url, self.api_key = resolve_llm_connection(settings, secrets)
        self._client = None

    # ── публичный интерфейс ──────────────────────────────────────────

    async def generate(
        self, messages: list[dict[str, str]], **overrides: Any
    ) -> tuple[str, dict[str, int]]:
        """Получить ответ целиком. Возвращает (текст, usage)."""
        client = self._get_client()
        params = self._request_params(overrides)
        try:
            response = await client.chat.completions.create(
                messages=messages, stream=False, **params
            )
        except Exception as exc:
            raise self._translate_error(exc) from exc

        text = response.choices[0].message.content or ""
        usage = self._extract_usage(response.usage, messages, text)
        return text, usage

    async def generate_stream(
        self, messages: list[dict[str, str]], **overrides: Any
    ) -> AsyncIterator[tuple[str, Any]]:
        """Стриминг ответа. События: ("token", str), в конце ("usage", dict)."""
        client = self._get_client()
        params = self._request_params(overrides)
        try:
            # Точный usage в конце стрима (иначе токены только оцениваются);
            # провайдеры из списка поддерживают stream_options
            if self.settings.provider in USAGE_IN_STREAM:
                params.setdefault("stream_options", {"include_usage": True})
            stream = await client.chat.completions.create(
                messages=messages, stream=True, **params
            )
        except Exception as exc:
            raise self._translate_error(exc) from exc

        collected: list[str] = []
        usage = None
        try:
            async for chunk in stream:
                if chunk.usage is not None:  # некоторые провайдеры шлют usage в конце
                    usage = chunk.usage
                if chunk.choices and chunk.choices[0].delta.content:
                    token = chunk.choices[0].delta.content
                    collected.append(token)
                    yield "token", token
        except Exception as exc:
            raise self._translate_error(exc) from exc

        answer = "".join(collected)
        yield "usage", self._extract_usage(usage, messages, answer)

    async def list_models(self) -> list[str]:
        """Список моделей провайдера (для Ollama — что уже скачано)."""
        client = self._get_client()
        try:
            response = await client.models.list()
        except Exception as exc:
            raise self._translate_error(exc) from exc
        return sorted(model.id for model in response.data)

    # ── внутренности ─────────────────────────────────────────────────

    def _get_client(self):
        if self._client is None:
            preset = LLM_PRESETS[self.settings.provider]
            if preset.needs_key and not self.api_key:
                env_var = (preset.secret_field or "").upper()
                raise AppError(
                    f"API-ключ для провайдера «{preset.title}» не задан.",
                    hint=f"Добавьте {env_var} в файл .env (см. .env.example) "
                         "и перезапустите приложение, либо выберите другого "
                         "провайдера в Настройках → LLM.",
                    status_code=401,
                )
            from openai import AsyncOpenAI

            self._client = AsyncOpenAI(
                base_url=self.base_url,
                # Ollama и LM Studio не проверяют ключ, но SDK требует непустую строку
                api_key=self.api_key or "not-needed",
                timeout=self.settings.timeout_seconds,
                max_retries=self.settings.max_retries,
            )
        return self._client

    def _request_params(self, overrides: dict[str, Any]) -> dict[str, Any]:
        params = {
            "model": self.settings.model,
            "temperature": self.settings.temperature,
            "max_tokens": self.settings.max_tokens,
        }
        # Рассуждающие модели (Ollama gemma/qwen3, OpenAI o-серии): LLM_REASONING_EFFORT
        # none|low|medium|high. Пусто - параметр не передаётся вовсе.
        effort = os.getenv("LLM_REASONING_EFFORT", "").strip()
        if effort:
            params["reasoning_effort"] = effort
        params.update(overrides)
        return params

    @staticmethod
    def _extract_usage(usage, messages: list[dict[str, str]], answer: str) -> dict[str, int]:
        if usage is not None:
            return {
                "prompt_tokens": usage.prompt_tokens,
                "completion_tokens": usage.completion_tokens,
                "estimated": False,
            }
        # Провайдер не вернул usage (частая история у локальных серверов) — оцениваем
        prompt_text = "\n".join(m["content"] for m in messages)
        return {
            "prompt_tokens": estimate_tokens(prompt_text),
            "completion_tokens": estimate_tokens(answer),
            "estimated": True,
        }

    def _translate_error(self, exc: Exception) -> AppError:
        """Перевести ошибку провайдера в понятную пользователю подсказку."""
        if isinstance(exc, AppError):
            return exc

        provider = self.settings.provider
        preset = LLM_PRESETS[provider]
        message = str(exc)
        logger.warning("Ошибка LLM-провайдера {}: {}", provider, message)

        # Импортируем типы ошибок лениво — модуль не должен требовать сеть при импорте
        try:
            from openai import (
                APIConnectionError,
                APITimeoutError,
                AuthenticationError,
                NotFoundError,
            )
        except ImportError:
            return AppError(f"Ошибка LLM: {message}", status_code=502)

        if isinstance(exc, AuthenticationError):
            env_var = (preset.secret_field or "API-ключ").upper()
            return AppError(
                f"Провайдер «{preset.title}» отклонил API-ключ.",
                hint=f"Проверьте {env_var} в файле .env — ключ неверный или истёк.",
                status_code=401,
            )
        if isinstance(exc, NotFoundError):
            hint = "Проверьте имя модели в Настройках → LLM."
            if provider == "ollama":
                hint = (f"Модель не скачана. Выполните: "
                        f"`docker compose exec ollama ollama pull {self.settings.model}`")
            return AppError(
                f"Модель «{self.settings.model}» не найдена у провайдера.",
                hint=hint,
                status_code=404,
            )
        if isinstance(exc, APIConnectionError | APITimeoutError):
            if provider == "ollama":
                return AppError(
                    "Ollama недоступен.",
                    hint="Запустите профиль с локальной LLM: "
                         "`docker compose --profile local-llm up`. "
                         "Без Docker: установите Ollama и выполните `ollama serve`.",
                    status_code=503,
                )
            if provider == "lmstudio":
                return AppError(
                    "LM Studio недоступен.",
                    hint="Откройте LM Studio, загрузите модель и включите "
                         "локальный сервер (вкладка «Local Server»).",
                    status_code=503,
                )
            return AppError(
                f"Не удалось подключиться к «{preset.title}» ({self.base_url}).",
                hint="Проверьте адрес API и интернет-соединение.",
                status_code=503,
            )
        return AppError(f"Ошибка LLM-провайдера: {message}", status_code=502)
