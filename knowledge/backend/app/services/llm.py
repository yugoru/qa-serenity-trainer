"""LLMService — единый клиент для любого OpenAI-совместимого API.

Один и тот же код работает с любым провайдером из реестра
config/providers.toml (Yandex AI Studio, GigaChat, ProxyAPI, DeepSeek,
OpenAI, Claude, Ollama...): меняются только адрес, ключ, заголовки и модель.

Провайдеры поддерживают разные подмножества параметров OpenAI. Если
провайдер ответил 400 на неизвестный ему параметр (stream_options,
response_format, temperature...), запрос повторяется без этого параметра,
а параметр запоминается как неподдерживаемый до конца жизни клиента.

Ошибки провайдера переводятся в человеческие подсказки: пользователь
видит не «Connection refused», а «Ollama недоступен — выполните
docker compose --profile local-llm up».
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from typing import Any

from loguru import logger

from backend.app.core.errors import AppError
from backend.app.core.providers import ProviderError, drop_unsupported
from backend.app.core.settings import (
    LLMSettings,
    Secrets,
    resolve_llm_connection,
)


def estimate_tokens(text: str) -> int:
    """Грубая оценка числа токенов, когда провайдер не вернул usage."""
    return max(1, len(text) // 4)


def _error_status(exc: Exception) -> int:
    return int(getattr(exc, "status_code", 0) or 0)


def _error_text(exc: Exception) -> str:
    body = getattr(exc, "body", None)
    return f"{exc} {body}" if body else str(exc)


class LLMService:
    """Асинхронный клиент LLM с переводом ошибок на человеческий язык."""

    def __init__(self, settings: LLMSettings, secrets: Secrets | None = None):
        self.settings = settings
        self.connection = resolve_llm_connection(settings, secrets)
        self.base_url = self.connection.base_url
        self.api_key = self.connection.api_key
        self.provider = self.connection.provider
        self._client = None
        self._unsupported: set[str] = set()  # параметры, на которые провайдер ответил 400

    # ── публичный интерфейс ──────────────────────────────────────────

    async def generate(
        self, messages: list[dict[str, str]], **overrides: Any
    ) -> tuple[str, dict[str, int]]:
        """Получить ответ целиком. Возвращает (текст, usage)."""
        response = await self._create(messages, stream=False, **overrides)
        text = (response.choices[0].message.content or "") if response.choices else ""
        usage = self._extract_usage(response.usage, messages, text)
        return text, usage

    async def generate_stream(
        self, messages: list[dict[str, str]], **overrides: Any
    ) -> AsyncIterator[tuple[str, Any]]:
        """Стриминг ответа. События: ("token", str), в конце ("usage", dict)."""
        # Точный usage в конце стрима; провайдеры без stream_options ответят 400,
        # и параметр уберется автоматически (см. _create)
        overrides.setdefault("stream_options", {"include_usage": True})
        stream = await self._create(messages, stream=True, **overrides)

        collected: list[str] = []
        usage = None
        try:
            async for chunk in stream:
                if getattr(chunk, "usage", None) is not None:  # usage в последнем чанке
                    usage = chunk.usage
                # Чанк с usage у части провайдеров приходит с пустым choices
                if chunk.choices and chunk.choices[0].delta.content:
                    token = chunk.choices[0].delta.content
                    collected.append(token)
                    yield "token", token
        except Exception as exc:
            raise self._translate_error(exc) from exc

        answer = "".join(collected)
        yield "usage", self._extract_usage(usage, messages, answer)

    async def _create(self, messages: list[dict[str, str]], *, stream: bool, **overrides: Any):
        client = self._get_client()
        params = self._request_params(overrides)
        for name in self._unsupported:
            if name == "max_tokens" and "max_tokens" in params:
                params["max_completion_tokens"] = params.pop("max_tokens")
            else:
                params.pop(name, None)
        for _ in range(5):  # каждый повтор убирает не больше одного параметра
            try:
                headers = await asyncio.to_thread(self.connection.auth_headers)
                return await client.chat.completions.create(
                    messages=messages, stream=stream, extra_headers=headers, **params
                )
            except Exception as exc:
                dropped = drop_unsupported(params, _error_status(exc), _error_text(exc))
                if not dropped:
                    raise self._translate_error(exc) from exc
                logger.info("Провайдер {} не принимает {}: повторяю без него",
                            self.provider.id, dropped)
                self._unsupported.add(dropped)
        raise AppError("Провайдер отклоняет запрос даже без необязательных параметров.",
                       status_code=502)

    async def list_models(self) -> list[str]:
        """Список моделей провайдера (для Ollama — что уже скачано)."""
        client = self._get_client()
        try:
            headers = await asyncio.to_thread(self.connection.auth_headers)
            response = await client.models.list(extra_headers=headers)
        except Exception as exc:
            raise self._translate_error(exc) from exc
        return sorted(model.id for model in response.data)

    # ── внутренности ─────────────────────────────────────────────────

    def _get_client(self):
        if self._client is None:
            if self.connection.missing:
                names = ", ".join(self.connection.missing)
                raise AppError(
                    f"Для провайдера «{self.provider.title}» не хватает настроек: {names}.",
                    hint="Добавьте их в файл .env (см. .env.example) и перезапустите "
                         "приложение, либо выберите другого провайдера в Настройках → LLM. "
                         "Проверка подключения: make llm-check.",
                    status_code=401,
                )
            from openai import AsyncOpenAI

            http_client = None
            if self.connection.verify is not True:
                import httpx

                http_client = httpx.AsyncClient(verify=self.connection.verify,
                                                timeout=self.settings.timeout_seconds)
            self._client = AsyncOpenAI(
                base_url=self.base_url,
                # Авторизация уходит заголовками из реестра (extra_headers);
                # SDK требует непустой ключ
                api_key=self.api_key or "not-needed",
                timeout=self.settings.timeout_seconds,
                max_retries=self.settings.max_retries,
                http_client=http_client,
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

        provider = self.provider.id
        preset = self.provider
        message = str(exc)
        if isinstance(exc, ProviderError):
            return AppError(str(exc), status_code=401)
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
            env_var = preset.key_env or "API-ключ"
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
