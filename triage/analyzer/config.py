"""Конфигурация триажа: проект (спека, адрес, тесты, трекер) и модель.

Источники, от низшего приоритета к высшему:
1. значения по умолчанию - пример Serenity из этого репозитория;
2. файл .env (ищется в текущем каталоге и выше, затем в корне репозитория);
3. переменные окружения;
4. флаги командной строки (--openapi, --tests-dir, --tracker, ...).

Относительные пути считаются от каталога triage/, поэтому значения
по умолчанию (../product-docs/openapi.yaml, ../tests) работают из любого
места. Для своего проекта задайте OPENAPI_PATH, BASE_URL, TESTS_DIR
и трекер в .env - код менять не нужно.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import find_dotenv, load_dotenv

TRIAGE_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = TRIAGE_ROOT.parent


@dataclass(frozen=True)
class Preset:
    base_url: str
    key_env: str | None
    model: str
    model_hard: str | None = None


# Те же имена провайдеров и ключей, что у knowledge: один .env на оба инструмента
PRESETS: dict[str, Preset] = {
    "deepseek": Preset("https://api.deepseek.com", "DEEPSEEK_API_KEY",
                       "deepseek-chat", "deepseek-reasoner"),
    "openai": Preset("https://api.openai.com/v1", "OPENAI_API_KEY", "gpt-4o-mini", "gpt-4o"),
    "openrouter": Preset("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY",
                         "deepseek/deepseek-chat", None),
    "ollama": Preset("http://localhost:11434/v1", None, "qwen2.5:7b-instruct", None),
    "lmstudio": Preset("http://localhost:1234/v1", None, "local-model", None),
    "custom": Preset("", "CUSTOM_LLM_API_KEY", "", None),
    "fake": Preset("", None, "fake-triage", None),
}

TRACKERS = ("none", "serenity", "http", "jira")


def _path(value: str) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else (TRIAGE_ROOT / path).resolve()


@dataclass
class LLMConfig:
    provider: str
    base_url: str
    api_key: str
    model: str
    model_hard: str
    max_tokens: int = 1800
    timeout: int = 120
    # Для рассуждающих моделей (Ollama, OpenAI o-серии): none|low|medium|high.
    # Пусто - параметр не передаётся.
    reasoning_effort: str = ""


@dataclass
class Config:
    openapi_path: Path
    base_url: str
    tests_dirs: list[Path]
    tracker: str
    issues_url: str
    jira_url: str
    jira_project: str
    jira_user: str
    jira_token: str
    trainer_token: str
    out_dir: Path
    cache_path: Path
    prices_path: Path
    llm: LLMConfig
    extra: dict[str, str] = field(default_factory=dict)


def load_env() -> None:
    """Подхватить .env: из текущего каталога вверх, затем из корня репозитория."""
    found = find_dotenv(usecwd=True)
    if found:
        load_dotenv(found)
    load_dotenv(REPO_ROOT / ".env")


def llm_config(env: dict[str, str]) -> LLMConfig:
    provider = (env.get("LLM_PROVIDER") or "deepseek").strip().lower()
    if provider not in PRESETS:
        raise ValueError(
            f"LLM_PROVIDER={provider}: неизвестный провайдер. Допустимо: {', '.join(PRESETS)}"
        )
    preset = PRESETS[provider]
    base_url = env.get("LLM_BASE_URL") or preset.base_url
    if provider == "ollama" and not env.get("LLM_BASE_URL") and env.get("OLLAMA_PORT"):
        base_url = f"http://localhost:{env['OLLAMA_PORT']}/v1"  # Ollama из compose
    if provider == "ollama" and env.get("TRIAGE_OLLAMA_URL"):
        base_url = env["TRIAGE_OLLAMA_URL"]
    api_key = env.get("LLM_API_KEY") or (env.get(preset.key_env, "") if preset.key_env else "")
    model = env.get("LLM_MODEL") or preset.model
    try:
        max_tokens = int(env.get("LLM_MAX_TOKENS") or 1800)
    except ValueError:
        raise ValueError("LLM_MAX_TOKENS должно быть целым числом") from None
    return LLMConfig(
        provider=provider,
        base_url=base_url,
        api_key=api_key,
        model=model,
        model_hard=env.get("LLM_MODEL_HARD") or preset.model_hard or model,
        max_tokens=max_tokens,
        reasoning_effort=(env.get("LLM_REASONING_EFFORT") or "").strip(),
    )


def load_config(env: dict[str, str] | None = None) -> Config:
    if env is None:
        load_env()
        env = dict(os.environ)
    base_url = (env.get("BASE_URL") or env.get("SERENITY_URL") or "http://localhost:8080")
    tracker = (env.get("TRACKER") or "none").strip().lower()
    if tracker not in TRACKERS:
        raise ValueError(f"TRACKER={tracker}: допустимо {', '.join(TRACKERS)}")
    issues_url = env.get("ISSUES_URL") or ""
    if tracker == "serenity" and not issues_url:
        issues_url = f"{base_url.rstrip('/')}/trainer/api/issues"
    tests = env.get("TESTS_DIR") or "../tests"
    return Config(
        openapi_path=_path(env.get("OPENAPI_PATH") or "../product-docs/openapi.yaml"),
        base_url=base_url.rstrip("/"),
        tests_dirs=[_path(p) for p in tests.split(os.pathsep) if p.strip()],
        tracker=tracker,
        issues_url=issues_url,
        jira_url=(env.get("JIRA_URL") or "").rstrip("/"),
        jira_project=env.get("JIRA_PROJECT") or "",
        jira_user=env.get("JIRA_USER") or "",
        jira_token=env.get("JIRA_TOKEN") or "",
        trainer_token=env.get("TRAINER_TOKEN") or "",
        out_dir=_path(env.get("TRIAGE_OUT") or "output"),
        cache_path=_path(env.get("TRIAGE_CACHE") or ".triage-cache/verdicts.json"),
        prices_path=_path(env.get("PRICES_FILE") or "../knowledge/config/prices.yaml"),
        llm=llm_config(env),
    )
