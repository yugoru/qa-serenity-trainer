"""triage на общем реестре провайдеров: авторизация и адаптация к параметрам.

Провайдера изображает поддельный сервер из knowledge/tests/mock_llm.py.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from analyzer.config import llm_config
from analyzer.llm import LLMClient, LLMError

MOCK_PATH = Path(__file__).resolve().parents[2] / "knowledge" / "tests" / "mock_llm.py"
_spec = importlib.util.spec_from_file_location("mock_llm", MOCK_PATH)
mock_llm = importlib.util.module_from_spec(_spec)
sys.modules["mock_llm"] = mock_llm
_spec.loader.exec_module(mock_llm)

VERDICT = json.dumps({
    "category": "product_bug", "confidence": 0.9, "root_cause": "Сервер отвечает 500",
    "evidence": ["HTTP 500 в шаге оплаты"], "next_action": "Завести баг",
}, ensure_ascii=False)


def client_for(env: dict[str, str]) -> LLMClient:
    return LLMClient.from_config(llm_config(env), prompt="Отвечай JSON.")


def test_raw_auth_and_dropped_json_mode():
    with mock_llm.MockProvider(expect_auth="raw-key", reject=("response_format",),
                               answer=VERDICT) as mock:
        client = client_for({"LLM_PROVIDER": "gptunnel", "GPTUNNEL_API_KEY": "raw-key",
                             "LLM_BASE_URL": mock.url + "/v1", "LLM_MODEL": "m"})
        content, usage = client._chat("m", "контекст", 500)
        client._chat("m", "контекст", 500)
    assert json.loads(content)["category"] == "product_bug"
    assert usage.prompt_tokens == 7
    assert "response_format" not in mock.requests[-1]["body"]
    # второй запрос сразу без response_format: провайдер запомнен
    assert len(mock.requests) == 3


def test_yandex_headers():
    with mock_llm.MockProvider(expect_auth="Bearer yk", answer=VERDICT,
                               expect_headers={"OpenAI-Project": "b1g"}) as mock:
        client = client_for({"LLM_PROVIDER": "yandex", "YANDEX_API_KEY": "yk",
                             "YANDEX_FOLDER_ID": "b1g", "LLM_BASE_URL": mock.url + "/v1"})
        client._chat(client.model, "контекст", 500)
    assert mock.requests[-1]["body"]["model"] == "gpt://b1g/aliceai-llm-flash"


def test_gigachat_token():
    mock_provider = mock_llm.MockProvider(oauth_key="ak", expect_auth="Bearer tok-123",
                                          answer=VERDICT)
    with mock_provider as mock:
        client = client_for({"LLM_PROVIDER": "gigachat", "GIGACHAT_AUTH_KEY": "ak",
                             "GIGACHAT_OAUTH_URL": mock.url + "/oauth",
                             "LLM_BASE_URL": mock.url + "/v1"})
        client._chat(client.model, "контекст", 500)
    assert mock.oauth_calls == 1


def test_missing_settings_named():
    with pytest.raises(LLMError, match="YANDEX_FOLDER_ID"):
        client_for({"LLM_PROVIDER": "yandex", "YANDEX_API_KEY": "k"})


def test_every_registry_provider_builds_config():
    from analyzer.config import providers

    for pid in providers.load_registry():
        config = llm_config({"LLM_PROVIDER": pid})
        assert config.provider == pid
