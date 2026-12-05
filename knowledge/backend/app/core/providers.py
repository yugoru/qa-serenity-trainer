"""Провайдеры моделей: чтение реестра config/providers.toml и сборка подключения.

Один модуль на все инструменты: knowledge импортирует его как пакет, triage,
tools/doctor.py и tools/llm_check.py загружают этот же файл по пути. Поэтому
здесь только стандартная библиотека Python 3.11+.

Что умеет:
- читать реестр и подставлять переменные .env в адрес, модель и заголовки;
- собирать заголовки авторизации: Bearer, ключ без Bearer, токен GigaChat
  (обмен ключа авторизации на токен на 30 минут с кэшем);
- подсказывать, какой параметр убрать, если провайдер ответил 400 на
  неизвестный ему параметр (stream_options, response_format, temperature...).
"""

from __future__ import annotations

import json
import os
import re
import ssl
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

# knowledge/backend/app/core/providers.py -> knowledge/config/providers.toml
DEFAULT_REGISTRY = Path(__file__).resolve().parents[3] / "config" / "providers.toml"
GIGACHAT_OAUTH_URL = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
AUTH_TYPES = ("bearer", "raw", "gigachat", "none")
_VAR = re.compile(r"\$\{([A-Z0-9_]+)\}")


class ProviderError(ValueError):
    """Неизвестный провайдер или ошибка в реестре."""


@dataclass(frozen=True)
class Provider:
    id: str
    title: str
    group: str = "global"
    base_url: str = ""
    key_env: str = ""
    key_optional: bool = False
    auth: str = "bearer"
    model: str = ""
    model_hard: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    require_env: tuple[str, ...] = ()
    payment: str = ""
    free: str = ""
    signup: str = ""
    docs: str = ""
    note: str = ""
    verified: bool = True

    @property
    def needs_key(self) -> bool:
        return bool(self.key_env) and not self.key_optional and self.auth != "none"


def registry_path(env: dict[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    return Path(env.get("PROVIDERS_FILE") or DEFAULT_REGISTRY)


@lru_cache(maxsize=8)
def _load(path: str, mtime: float) -> dict[str, Provider]:  # mtime - ключ кэша
    with open(path, "rb") as fh:
        data = tomllib.load(fh)
    result: dict[str, Provider] = {}
    for pid, raw in (data.get("providers") or {}).items():
        auth = raw.get("auth", "bearer")
        if auth not in AUTH_TYPES:
            raise ProviderError(f"{path}: провайдер {pid}: auth={auth}, допустимо {AUTH_TYPES}")
        if not raw.get("title"):
            raise ProviderError(f"{path}: провайдер {pid}: нет title")
        result[pid] = Provider(
            id=pid, title=raw["title"], group=raw.get("group", "global"),
            base_url=raw.get("base_url", ""), key_env=raw.get("key_env", ""),
            key_optional=bool(raw.get("key_optional", False)), auth=auth,
            model=raw.get("model", ""), model_hard=raw.get("model_hard", ""),
            headers=dict(raw.get("headers", {})),
            require_env=tuple(raw.get("require_env", ())),
            payment=raw.get("payment", ""), free=raw.get("free", ""),
            signup=raw.get("signup", ""), docs=raw.get("docs", ""),
            note=raw.get("note", ""), verified=bool(raw.get("verified", True)),
        )
    if not result:
        raise ProviderError(f"{path}: в реестре нет ни одного провайдера")
    return result


def load_registry(path: Path | str | None = None) -> dict[str, Provider]:
    path = Path(path) if path else registry_path()
    if not path.exists():
        raise ProviderError(f"Не найден реестр провайдеров: {path}")
    return _load(str(path), path.stat().st_mtime)


def get_provider(pid: str, path: Path | str | None = None) -> Provider:
    registry = load_registry(path)
    pid = (pid or "").strip().lower()
    if pid not in registry:
        raise ProviderError(
            f"LLM_PROVIDER={pid}: неизвестный провайдер. Допустимо: {', '.join(registry)}"
        )
    return registry[pid]


def read_env_file(path: Path | str) -> dict[str, str]:
    """Простой разбор .env: KEY=VALUE, комментарии, кавычки. Код не выполняется."""
    result: dict[str, str] = {}
    path = Path(path)
    if not path.is_file():
        return result
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if value[:1] in "\"'" and value[-1:] == value[:1] and len(value) > 1:
            value = value[1:-1]
        else:
            value = value.split(" #", 1)[0].strip()
        result[key.strip().removeprefix("export ").strip()] = value
    return result


def expand(value: str, env: dict[str, str], missing: set[str]) -> str:
    def sub(match: re.Match) -> str:
        name = match.group(1)
        if not env.get(name):
            missing.add(name)
            return f"<{name}>"
        return env[name]

    return _VAR.sub(sub, value or "")


# ─── GigaChat: ключ авторизации -> токен на 30 минут ───────────────────────

_token_cache: dict[str, tuple[str, float]] = {}


def ssl_context(verify: bool | str) -> ssl.SSLContext:
    if verify is False:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    if isinstance(verify, str):
        return ssl.create_default_context(cafile=verify)
    return ssl.create_default_context()


def gigachat_token(auth_key: str, *, scope: str = "GIGACHAT_API_PERS",
                   verify: bool | str = True, url: str = GIGACHAT_OAUTH_URL,
                   timeout: float = 30) -> str:
    """Обменять ключ авторизации GigaChat на токен (живет 30 минут, кэшируется)."""
    cache_key = f"{url}|{scope}|{auth_key}"
    cached = _token_cache.get(cache_key)
    if cached and cached[1] - time.time() > 60:
        return cached[0]
    request = urllib.request.Request(
        url, data=urllib.parse.urlencode({"scope": scope}).encode(), method="POST",
        headers={"Authorization": f"Basic {auth_key}", "RqUID": str(uuid.uuid4()),
                 "Content-Type": "application/x-www-form-urlencoded",
                 "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=ssl_context(verify)) as resp:
            body = json.load(resp)
    except urllib.error.HTTPError as err:
        detail = err.read().decode("utf-8", "replace")[:300]
        raise ProviderError(
            f"GigaChat не выдал токен ({err.code}): {detail}. Проверь GIGACHAT_AUTH_KEY "
            "(это 'Authorization key' из личного кабинета) и GIGACHAT_SCOPE."
        ) from err
    except ssl.SSLError as err:
        raise ProviderError(
            "GigaChat: ошибка сертификата. Скачай корневой сертификат НУЦ Минцифры "
            "(https://developers.sber.ru/docs/ru/gigachat/certificates) и укажи путь в "
            f"GIGACHAT_CA_BUNDLE. Подробности: {err}"
        ) from err
    except urllib.error.URLError as err:
        if isinstance(err.reason, ssl.SSLError):
            raise ProviderError(
                "GigaChat: ошибка сертификата. Укажи сертификат НУЦ Минцифры в "
                "GIGACHAT_CA_BUNDLE (https://developers.sber.ru/docs/ru/gigachat/certificates)."
            ) from err
        raise ProviderError(f"GigaChat: нет связи с {url}: {err.reason}") from err
    token = body.get("access_token")
    if not token:
        raise ProviderError(f"GigaChat: в ответе нет access_token: {str(body)[:200]}")
    expires = float(body.get("expires_at", 0)) / 1000 or time.time() + 25 * 60
    _token_cache[cache_key] = (token, expires)
    return token


# ─── Подключение ───────────────────────────────────────────────────────────


@dataclass
class Connection:
    """Все, что нужно клиенту: адрес, модель, заголовки, проверка TLS."""

    provider: Provider
    base_url: str
    model: str
    model_hard: str
    api_key: str
    headers: dict[str, str]
    verify: bool | str = True
    missing: list[str] = field(default_factory=list)  # чего не хватает в .env
    env: dict[str, str] = field(default_factory=dict, repr=False)

    @property
    def ready(self) -> bool:
        return not self.missing

    def auth_headers(self) -> dict[str, str]:
        """Заголовки запроса, включая авторизацию. Для GigaChat получает токен."""
        result = dict(self.headers)
        auth = self.provider.auth
        if auth == "none" or not self.api_key:
            return result
        if auth == "raw":
            result["Authorization"] = self.api_key
        elif auth == "gigachat":
            token = gigachat_token(
                self.api_key, scope=self.env.get("GIGACHAT_SCOPE") or "GIGACHAT_API_PERS",
                verify=self.verify, url=self.env.get("GIGACHAT_OAUTH_URL") or GIGACHAT_OAUTH_URL)
            result["Authorization"] = f"Bearer {token}"
        else:
            result["Authorization"] = f"Bearer {self.api_key}"
        return result

    def describe(self) -> str:
        key = "ключ задан" if self.api_key else ("ключ не нужен" if not self.provider.needs_key
                                                  else "НЕТ КЛЮЧА")
        return f"{self.provider.id} / {self.model or '<модель не задана>'} ({self.base_url}, {key})"


def _ca_path(value: str) -> str:
    """Путь к сертификату: как есть, от текущей папки или от корня репозитория."""
    path = Path(value).expanduser()
    if path.is_absolute() or path.exists():
        return str(path)
    repo_root = DEFAULT_REGISTRY.parents[2]  # knowledge/config/.. -> корень репозитория
    candidate = repo_root / path
    return str(candidate) if candidate.exists() else str(path)


def _verify(provider: Provider, env: dict[str, str]) -> bool | str:
    """Проверка TLS: True, False (только для отладки) или путь к CA-сертификату."""
    bundle = env.get("LLM_CA_BUNDLE")
    if provider.id == "gigachat":
        bundle = env.get("GIGACHAT_CA_BUNDLE") or bundle
        if not bundle and env.get("GIGACHAT_VERIFY_SSL", "").strip().lower() in (
                "0", "false", "no", "off"):
            return False
    return _ca_path(bundle) if bundle else True


def connect(pid: str, env: dict[str, str] | None = None, *, model: str | None = None,
            model_hard: str | None = None, base_url: str | None = None,
            registry: Path | str | None = None) -> Connection:
    """Собрать подключение. Явные model/base_url важнее LLM_MODEL/LLM_BASE_URL из env."""
    env = dict(os.environ if env is None else env)
    provider = get_provider(pid, registry or registry_path(env))
    missing: set[str] = set()
    url = base_url or env.get("LLM_BASE_URL") or expand(provider.base_url, env, missing)
    if provider.id == "ollama" and not (base_url or env.get("LLM_BASE_URL")):
        url = env.get("OLLAMA_BASE_URL") or url
    if provider.id == "lmstudio" and not (base_url or env.get("LLM_BASE_URL")):
        url = env.get("LMSTUDIO_BASE_URL") or url
    chosen = model or env.get("LLM_MODEL") or expand(provider.model, env, missing)
    hard = (model_hard or env.get("LLM_MODEL_HARD")
            or (expand(provider.model_hard, env, missing) if provider.model_hard else "")
            or chosen)
    headers = {k: expand(v, env, missing) for k, v in provider.headers.items()}
    api_key = env.get("LLM_API_KEY") or (env.get(provider.key_env, "") if provider.key_env else "")
    if provider.needs_key and not api_key:
        missing.add(provider.key_env)
    for name in provider.require_env:
        if not env.get(name):
            missing.add(name)
    if not url and provider.id not in ("fake",):
        missing.add("LLM_BASE_URL")
    if not chosen and provider.id not in ("fake",):
        missing.add("LLM_MODEL")
    return Connection(provider=provider, base_url=url.rstrip("/"), model=chosen,
                      model_hard=hard, api_key=api_key, headers=headers,
                      verify=_verify(provider, env), missing=sorted(missing), env=env)


# ─── Адаптация к провайдеру: что убрать после ответа 400 ───────────────────

# параметр -> слова в тексте ошибки, по которым понятно, что он не поддерживается
_UNSUPPORTED = (
    ("stream_options", ("stream_options", "include_usage")),
    ("response_format", ("response_format", "json_object", "json mode", "json_schema")),
    ("reasoning_effort", ("reasoning_effort", "reasoning")),
    ("temperature", ("temperature",)),
    ("top_p", ("top_p",)),
)


def drop_unsupported(params: dict[str, Any], status: int, message: str) -> str | None:
    """Убрать из params параметр, на который провайдер ответил 400/422.

    Возвращает имя убранного (или переименованного) параметра, либо None,
    если повторять запрос бессмысленно.
    """
    if status not in (400, 422):
        return None
    low = (message or "").lower()
    if "max_completion_tokens" in low and "max_tokens" in params:
        params["max_completion_tokens"] = params.pop("max_tokens")
        return "max_tokens"
    for name, words in _UNSUPPORTED:
        if name in params and any(word in low for word in words):
            params.pop(name)
            return name
    return None


def provider_table(path: Path | str | None = None) -> list[dict[str, Any]]:
    """Справка по всем провайдерам: для UI, README и make llm-check."""
    rows = []
    for provider in load_registry(path).values():
        rows.append({"id": provider.id, "title": provider.title, "group": provider.group,
                     "key_env": provider.key_env, "needs_key": provider.needs_key,
                     "require_env": list(provider.require_env), "model": provider.model,
                     "payment": provider.payment, "free": provider.free,
                     "signup": provider.signup, "docs": provider.docs, "note": provider.note,
                     "verified": provider.verified, "base_url": provider.base_url})
    return rows
