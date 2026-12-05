"""Коннекторы к провайдерам: реестр, авторизация, адаптация к параметрам.

Реальные провайдеры здесь не вызываются: особенности каждого изображает
поддельный сервер tests/mock_llm.py. Живая проверка - make llm-check.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

from backend.app.core import providers
from backend.app.core.settings import LLMSettings
from backend.app.services.llm import LLMService
from tests.mock_llm import MockProvider

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    """Тесты не видят настоящий .env и ключи из окружения разработчика."""
    monkeypatch.chdir(tmp_path)
    for name in list(__import__("os").environ):
        if name.startswith(("LLM_", "GIGACHAT_")) or name.endswith(("_API_KEY", "_AUTH_KEY")):
            monkeypatch.delenv(name, raising=False)
    providers._token_cache.clear()


# ── реестр ───────────────────────────────────────────────────────────


def test_registry_is_consistent():
    registry = providers.load_registry()
    assert {"yandex", "gigachat", "cloudru", "proxyapi", "deepseek", "anthropic",
            "ollama", "custom", "fake"} <= set(registry)
    for p in registry.values():
        assert p.group in {"ru", "global", "local", "service"}, p.id
        if p.group != "service":
            assert p.base_url.startswith(("https://", "http://localhost")), p.id
            assert p.model, p.id
            assert p.docs.startswith("https://"), p.id
        if p.key_env:
            assert re.fullmatch(r"[A-Z0-9_]+", p.key_env), p.id


def test_every_provider_documented_in_env_example():
    example = (REPO / ".env.example").read_text(encoding="utf-8")
    for p in providers.load_registry().values():
        if p.group == "service":
            continue
        assert f"LLM_PROVIDER={p.id}" in example, f"{p.id}: нет блока в .env.example"
        for name in [p.key_env, *p.require_env]:
            if name:
                assert name in example, f"{p.id}: {name} нет в .env.example"


def test_ruble_providers_are_listed_first_in_registry():
    groups = [p.group for p in providers.load_registry().values()]
    assert groups[0] == "ru"


# ── сборка подключения ───────────────────────────────────────────────


def test_yandex_folder_goes_to_model_and_header():
    conn = providers.connect("yandex", {"YANDEX_API_KEY": "k", "YANDEX_FOLDER_ID": "b1gfolder"})
    assert conn.ready
    assert conn.model == "gpt://b1gfolder/aliceai-llm-flash"
    assert conn.auth_headers() == {"OpenAI-Project": "b1gfolder", "Authorization": "Bearer k"}


def test_missing_settings_are_named():
    conn = providers.connect("yandex", {})
    assert conn.missing == ["YANDEX_API_KEY", "YANDEX_FOLDER_ID"]
    assert providers.connect("ollama", {}).missing == []
    assert providers.connect("custom", {}).missing == ["LLM_BASE_URL", "LLM_MODEL"]


def test_explicit_settings_win_over_registry():
    conn = providers.connect("deepseek", {"DEEPSEEK_API_KEY": "k", "LLM_MODEL": "env-model"},
                             model="ui-model")
    assert conn.model == "ui-model"
    assert providers.connect("deepseek", {"LLM_MODEL": "env-model"}).model == "env-model"


def test_unknown_provider_is_value_error():
    with pytest.raises(ValueError, match="неизвестный провайдер"):
        providers.connect("nope", {})


def test_env_file_parser(tmp_path):
    env = tmp_path / ".env"
    env.write_text('# комментарий\nA=1\nB="два слова"\nC=3 # хвост\nexport D=4\n\n',
                   encoding="utf-8")
    assert providers.read_env_file(env) == {"A": "1", "B": "два слова", "C": "3", "D": "4"}


@pytest.mark.parametrize(("message", "dropped"), [
    ("Unrecognized request argument supplied: stream_options", "stream_options"),
    ("response_format type json_object is not supported", "response_format"),
    ("temperature: only 1 is allowed for this model", "temperature"),
    ("Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens' instead.", "max_tokens"),
])
def test_drop_unsupported(message, dropped):
    params = {"model": "m", "max_tokens": 5, "temperature": 0,
              "response_format": {"type": "json_object"}, "stream_options": {}}
    assert providers.drop_unsupported(params, 400, message) == dropped
    assert dropped not in params


def test_drop_unsupported_ignores_other_errors():
    params = {"model": "m", "stream_options": {}}
    assert providers.drop_unsupported(params, 401, "stream_options") is None
    assert providers.drop_unsupported(params, 400, "model not found") is None


# ── живой обмен с поддельным провайдером ─────────────────────────────


def service(provider: str, url: str, **kw) -> LLMService:
    return LLMService(LLMSettings(provider=provider, model="mock-model", base_url=url + "/v1",
                                  max_retries=0, **kw))


async def test_raw_key_without_bearer(monkeypatch):
    monkeypatch.setenv("GPTUNNEL_API_KEY", "raw-key")
    with MockProvider(expect_auth="raw-key") as mock:
        text, usage = await service("gptunnel", mock.url).generate(
            [{"role": "user", "content": "hi"}])
    assert text == '{"ok": true}'
    assert usage == {"prompt_tokens": 7, "completion_tokens": 3, "estimated": False}


async def test_yandex_project_header_reaches_provider(monkeypatch):
    monkeypatch.setenv("YANDEX_API_KEY", "yk")
    monkeypatch.setenv("YANDEX_FOLDER_ID", "b1g")
    with MockProvider(expect_auth="Bearer yk", expect_headers={"OpenAI-Project": "b1g"}) as mock:
        text, _ = await service("yandex", mock.url).generate([{"role": "user", "content": "hi"}])
    assert text


async def test_stream_without_stream_options_support(monkeypatch):
    """Провайдер отвечает 400 на stream_options: повтор без него, usage оценивается."""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    with MockProvider(reject=("stream_options",), usage_chunk_empty_choices=False) as mock:
        llm = service("deepseek", mock.url)
        events = [event async for event in llm.generate_stream(
            [{"role": "user", "content": "count"}])]
    tokens = [value for kind, value in events if kind == "token"]
    usage = dict(events)["usage"]
    assert "".join(tokens) == "Раз, два"
    assert usage["estimated"] is True
    assert "stream_options" not in mock.requests[-1]["body"]
    assert "stream_options" in llm._unsupported


async def test_usage_in_chunk_with_empty_choices(monkeypatch):
    monkeypatch.setenv("PROXYAPI_API_KEY", "k")
    with MockProvider(usage_chunk_empty_choices=True) as mock:
        events = [e async for e in service("proxyapi", mock.url).generate_stream(
            [{"role": "user", "content": "count"}])]
    assert dict(events)["usage"]["estimated"] is False


async def test_json_mode_dropped_when_unsupported(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    with MockProvider(reject=("response_format",)) as mock:
        text, _ = await service("anthropic", mock.url).generate(
            [{"role": "user", "content": "json"}], response_format={"type": "json_object"})
    assert text == '{"ok": true}'
    assert "response_format" not in mock.requests[-1]["body"]


async def test_gigachat_token_exchange_and_cache(monkeypatch):
    monkeypatch.setenv("GIGACHAT_AUTH_KEY", "base64key")
    with MockProvider(oauth_key="base64key", expect_auth="Bearer tok-123") as mock:
        monkeypatch.setenv("GIGACHAT_OAUTH_URL", mock.url + "/oauth")
        llm = service("gigachat", mock.url)
        await llm.generate([{"role": "user", "content": "1"}])
        await llm.generate([{"role": "user", "content": "2"}])
    assert mock.oauth_calls == 1  # токен живет 30 минут и берется из кэша
    assert all(r["headers"]["Authorization"] == "Bearer tok-123" for r in mock.requests)


async def test_gigachat_bad_key_is_explained(monkeypatch):
    from backend.app.core.errors import AppError

    monkeypatch.setenv("GIGACHAT_AUTH_KEY", "wrong")
    with MockProvider(oauth_key="right") as mock:
        monkeypatch.setenv("GIGACHAT_OAUTH_URL", mock.url + "/oauth")
        with pytest.raises(AppError, match="GIGACHAT_AUTH_KEY"):
            await service("gigachat", mock.url).generate([{"role": "user", "content": "1"}])


async def test_missing_key_message_names_variable():
    from backend.app.core.errors import AppError

    with pytest.raises(AppError, match="YANDEX_API_KEY"):
        await service("yandex", "http://127.0.0.1:9").generate([{"role": "user", "content": "1"}])


def test_llm_check_tool_against_mock(tmp_path):
    """tools/llm_check.py проходит все шаги на провайдере без stream_options и JSON-режима."""
    quirky = MockProvider(expect_auth="Bearer ck", reject=("stream_options", "response_format"))
    with quirky as mock:
        result = subprocess.run(
            [sys.executable, str(REPO / "tools" / "llm_check.py")],
            capture_output=True, text=True, cwd=tmp_path, timeout=60,
            env={"PATH": "/usr/bin:/bin", "LLM_PROVIDER": "custom", "CUSTOM_LLM_API_KEY": "ck",
                 "LLM_BASE_URL": mock.url + "/v1", "LLM_MODEL": "mock-model"},
        )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Итог: работает" in result.stdout
    assert "JSON по просьбе в промпте получен" in result.stdout
