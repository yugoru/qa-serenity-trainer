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

import importlib.util
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import find_dotenv, load_dotenv

TRIAGE_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = TRIAGE_ROOT.parent


def _load_providers():
    """Общий модуль провайдеров из knowledge: один реестр на все инструменты.

    Файл чистый stdlib, поэтому грузится по пути без установки knowledge.
    Реестр - knowledge/config/providers.toml (или PROVIDERS_FILE).
    """
    path = REPO_ROOT / "knowledge" / "backend" / "app" / "core" / "providers.py"
    spec = importlib.util.spec_from_file_location("workbench_providers", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("workbench_providers", module)
    spec.loader.exec_module(module)
    return module


providers = _load_providers()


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
    # Подключение из реестра провайдеров: заголовки авторизации, TLS, чего не хватает
    connection: Any = None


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
    env = dict(env)
    if provider == "ollama" and not env.get("LLM_BASE_URL"):
        if env.get("TRIAGE_OLLAMA_URL"):
            env["LLM_BASE_URL"] = env["TRIAGE_OLLAMA_URL"]
        elif env.get("OLLAMA_PORT"):
            env["LLM_BASE_URL"] = f"http://localhost:{env['OLLAMA_PORT']}/v1"  # Ollama из compose
        else:
            # OLLAMA_BASE_URL из .env рассчитан на контейнер knowledge, triage - на хосте
            env.pop("OLLAMA_BASE_URL", None)
    connection = providers.connect(provider, env)  # ValueError для неизвестного провайдера
    try:
        max_tokens = int(env.get("LLM_MAX_TOKENS") or 1800)
    except ValueError:
        raise ValueError("LLM_MAX_TOKENS должно быть целым числом") from None
    return LLMConfig(
        provider=provider,
        base_url=connection.base_url,
        api_key=connection.api_key,
        model=connection.model,
        model_hard=connection.model_hard,
        max_tokens=max_tokens,
        reasoning_effort=(env.get("LLM_REASONING_EFFORT") or "").strip(),
        connection=connection,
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
