#!/usr/bin/env python3
"""Проверка подключения к модели: make llm-check.

Берет провайдера из .env (LLM_PROVIDER) или из флага и по шагам проверяет то,
что нужно инструментам Workbench:

  1. настройки: ключ и другие переменные .env на месте;
  2. список моделей: GET /models, есть ли выбранная модель;
  3. ответ: обычный запрос chat/completions;
  4. JSON-режим: response_format json_object (нужен triage);
  5. стриминг: потоковый ответ и счетчик токенов в конце (нужен knowledge).

Если провайдер не принимает параметр, проверка повторяет запрос без него - так же,
как делают knowledge и triage - и пишет, что работает в упрощенном режиме.

    python tools/llm_check.py                    # провайдер из .env
    python tools/llm_check.py --provider yandex  # другой провайдер (ключ - из .env)
    python tools/llm_check.py --all              # все провайдеры, для которых есть ключ
    python tools/llm_check.py --list             # список моделей провайдера
    python tools/llm_check.py --providers        # справка: все провайдеры, оплата, бесплатный старт

Только стандартная библиотека, Python 3.11+. Ключи не печатаются.
Код выхода: 0 - все работает (возможно, в упрощенном режиме), 1 - не работает.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROVIDERS_PY = ROOT / "knowledge" / "backend" / "app" / "core" / "providers.py"
OK, WARN, FAIL = "OK", "WARN", "FAIL"
GROUP_TITLES = {"ru": "Оплата рублями", "local": "Локально, бесплатно",
                "global": "Зарубежные (нужна зарубежная карта)", "service": "Служебные"}


def load_providers():
    if sys.version_info < (3, 11):
        sys.exit("Нужен Python 3.11+ (модуль tomllib). Запустите через uv: uv run python tools/llm_check.py")
    spec = importlib.util.spec_from_file_location("workbench_providers", PROVIDERS_PY)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses ищут модуль в sys.modules
    spec.loader.exec_module(module)
    return module


providers = load_providers()


def read_env() -> dict[str, str]:
    import os

    env = providers.read_env_file(ROOT / ".env")
    env.update(os.environ)
    env.pop("OLLAMA_BASE_URL", None)  # адрес для контейнера knowledge, проверка идет с хоста
    return env


class Http:
    def __init__(self, conn, timeout: float):
        self.conn = conn
        self.timeout = timeout
        self.context = providers.ssl_context(conn.verify)

    def request(self, method: str, path: str, body: dict | None = None):
        headers = {"Content-Type": "application/json", "Accept": "application/json",
                   **self.conn.auth_headers()}
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.conn.base_url + path, data=data, headers=headers,
                                     method=method)
        return urllib.request.urlopen(req, timeout=self.timeout, context=self.context)

    def call(self, method: str, path: str, body: dict | None = None) -> tuple[int, str]:
        try:
            with self.request(method, path, body) as resp:
                return resp.status, resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode("utf-8", "replace")

    def chat(self, payload: dict, adapted: list[str]) -> tuple[int, str]:
        """chat/completions с повтором без неподдерживаемых параметров."""
        for _ in range(5):
            code, text = self.call("POST", "/chat/completions", payload)
            if code < 400:
                return code, text
            dropped = providers.drop_unsupported(payload, code, text)
            if not dropped:
                return code, text
            adapted.append(dropped)
        return code, text

    def stream(self, payload: dict, adapted: list[str]) -> tuple[int, str, list[str], dict | None]:
        for _ in range(5):
            try:
                resp = self.request("POST", "/chat/completions", payload)
            except urllib.error.HTTPError as err:
                text = err.read().decode("utf-8", "replace")
                dropped = providers.drop_unsupported(payload, err.code, text)
                if not dropped:
                    return err.code, text, [], None
                adapted.append(dropped)
                continue
            tokens, usage = [], None
            with resp:
                for raw in resp:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except ValueError:
                        continue
                    usage = chunk.get("usage") or usage
                    for choice in chunk.get("choices") or []:
                        piece = (choice.get("delta") or {}).get("content")
                        if piece:
                            tokens.append(piece)
            return 200, "", tokens, usage
        return 400, "провайдер отклоняет запрос", [], None


def short(text: str, limit: int = 160) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + "..."


def hint_for(code: int, text: str, conn) -> str:
    low = text.lower()
    if code in (401, 403):
        return f"ключ отклонен: проверьте {conn.provider.key_env or 'LLM_API_KEY'} в .env"
    if code == 402 or "balance" in low or "insufficient" in low or "баланс" in low:
        return "закончились деньги или не включена оплата у провайдера"
    if code == 404 or ("model" in low and code == 400):
        return "модель не найдена: проверьте LLM_MODEL (список - флаг --list)"
    if code == 429:
        return "лимит запросов: подождите или проверьте тариф"
    if code == 0:
        return "нет связи: интернет, VPN, прокси, адрес провайдера"
    return ""


def check(pid: str, env: dict[str, str], timeout: float, list_models: bool) -> bool:
    conn = providers.connect(pid, env)
    p = conn.provider
    print(f"\n== {p.title} ==")
    print(f"   адрес {conn.base_url or '-'}, модель {conn.model or '-'}")
    rows: list[tuple[str, str, str]] = []

    def row(status: str, step: str, text: str) -> None:
        rows.append((status, step, text))
        print(f"   [{status:4}] {step}: {text}")

    if pid == "fake":
        row(OK, "настройки", "fake - заглушка без сети, проверять нечего")
        return True
    if conn.missing:
        row(FAIL, "настройки", "не хватает в .env: " + ", ".join(conn.missing))
        if p.signup:
            print(f"          где взять: {p.signup}")
        return False
    row(OK, "настройки", "ключ задан" if conn.api_key else "ключ не нужен")
    if not p.verified:
        row(WARN, "реестр", "адрес провайдера не сверен с официальной документацией")

    http = Http(conn, timeout)
    try:
        code, text = http.call("GET", "/models")
    except (urllib.error.URLError, OSError, ValueError) as err:
        row(FAIL, "связь", f"{short(str(getattr(err, 'reason', err)))} - "
                           + hint_for(0, "", conn))
        return False
    if code == 200:
        try:
            ids = sorted(m.get("id", "") for m in json.loads(text).get("data", []))
        except (ValueError, AttributeError):
            ids = []
        found = not ids or conn.model in ids or any(i.endswith(conn.model) for i in ids)
        row(OK if found else WARN, "модели",
            f"доступно {len(ids)}" + ("" if found else f", '{conn.model}' среди них нет"))
        if list_models and ids:
            print("          " + "\n          ".join(ids))
    elif code in (401, 403):
        row(FAIL, "модели", f"{code}: {hint_for(code, text, conn)}")
        return False
    else:
        row(WARN, "модели", f"/models ответил {code} - у части провайдеров списка нет, это не страшно")

    base = {"model": conn.model, "temperature": 0, "max_tokens": 300}
    adapted: list[str] = []
    started = time.monotonic()
    try:
        code, text = http.chat({**base, "messages": [
            {"role": "user", "content": "Ответь одним словом по-русски: столица России?"}]}, adapted)
    except (urllib.error.URLError, OSError, ValueError) as err:
        row(FAIL, "ответ", short(str(getattr(err, "reason", err))))
        return False
    if code >= 400:
        row(FAIL, "ответ", f"{code}: {short(text)} {hint_for(code, text, conn)}")
        return False
    body = json.loads(text)
    answer = ((body.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    usage = body.get("usage") or {}
    row(OK if answer.strip() else WARN, "ответ",
        f"'{short(answer, 40)}' за {time.monotonic() - started:.1f} с, токенов "
        f"{usage.get('prompt_tokens', '?')}+{usage.get('completion_tokens', '?')}"
        + ("" if answer.strip() else " - пустой ответ: у рассуждающей модели мало max_tokens?"))

    json_adapted: list[str] = list(adapted)
    payload = {**base, "response_format": {"type": "json_object"}, "messages": [
        {"role": "system", "content": "Отвечай только JSON."},
        {"role": "user", "content": 'Верни JSON вида {"ok": true, "word": "<слово>"}.'}]}
    for name in adapted:
        payload.pop(name, None)
    code, text = http.chat(payload, json_adapted)
    if code >= 400:
        row(FAIL, "JSON-режим", f"{code}: {short(text)}")
    else:
        content = ((json.loads(text).get("choices") or [{}])[0].get("message") or {}).get(
            "content") or ""
        try:
            json.loads(content.strip().removeprefix("```json").removesuffix("```").strip())
            parsed = True
        except ValueError:
            parsed = False
        if "response_format" in json_adapted:
            row(WARN if parsed else FAIL, "JSON-режим",
                "провайдер не поддерживает response_format; JSON по просьбе в промпте "
                + ("получен" if parsed else "НЕ получен - triage будет переспрашивать"))
        else:
            row(OK if parsed else WARN, "JSON-режим",
                "поддерживается" if parsed else f"ответ не JSON: {short(content, 60)}")

    stream_adapted: list[str] = list(adapted)
    payload = {**base, "stream": True, "stream_options": {"include_usage": True},
               "messages": [{"role": "user", "content": "Посчитай от 1 до 5 через запятую."}]}
    for name in adapted:
        payload.pop(name, None)
    try:
        code, text, tokens, usage = http.stream(payload, stream_adapted)
    except (urllib.error.URLError, OSError, ValueError) as err:
        code, text, tokens, usage = 0, str(err), [], None
    if code >= 400 or code == 0:
        row(FAIL, "стриминг", f"{code}: {short(text)}")
    elif not tokens:
        row(WARN, "стриминг", "поток пришел без текста")
    else:
        row(OK if usage else WARN, "стриминг",
            f"{len(tokens)} кусочков; счетчик токенов "
            + ("приходит" if usage else "не приходит - knowledge будет оценивать токены примерно"))

    extra = sorted(set(adapted + json_adapted + stream_adapted) - {"response_format"})
    if extra:
        print(f"   Провайдер не принимает: {', '.join(extra)} - инструменты сами убирают эти параметры.")
    failed = any(status == FAIL for status, _, _ in rows)
    print("   Итог: " + ("НЕ РАБОТАЕТ" if failed else "работает"))
    return not failed


def print_providers() -> None:
    table = providers.provider_table()
    for group, title in GROUP_TITLES.items():
        print(f"\n{title}:")
        for row in table:
            if row["group"] != group:
                continue
            keys = " ".join([row["key_env"], *row["require_env"]]).strip() or "ключ не нужен"
            print(f"  {row['id']:11} {row['title']}")
            print(f"  {'':11} .env: LLM_PROVIDER={row['id']} {keys}")
            if row["payment"]:
                print(f"  {'':11} оплата: {row['payment']}")
            if row["free"] and row["free"] != "нет":
                print(f"  {'':11} бесплатно: {row['free']}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Проверка подключения к модели")
    parser.add_argument("--provider", help="id провайдера (по умолчанию LLM_PROVIDER из .env)")
    parser.add_argument("--all", action="store_true", help="все провайдеры с заданными ключами")
    parser.add_argument("--list", action="store_true", help="показать список моделей")
    parser.add_argument("--providers", action="store_true", help="справка по всем провайдерам")
    parser.add_argument("--timeout", type=float, default=90)
    args = parser.parse_args()
    if args.providers:
        print_providers()
        return 0
    env = read_env()
    if args.all:
        ids = [pid for pid, p in providers.load_registry().items()
               if p.group not in ("service", "local") and p.key_env and env.get(p.key_env)]
        if not ids:
            print("Ни одного ключа провайдера в .env не найдено. Справка: --providers")
            return 1
    else:
        pid = args.provider or env.get("LLM_PROVIDER") or ""
        if not pid:
            print("LLM_PROVIDER не задан. Выберите провайдера в .env (справка: --providers).")
            return 1
        if args.provider and args.provider != env.get("LLM_PROVIDER"):
            env = {k: v for k, v in env.items() if k not in ("LLM_MODEL", "LLM_MODEL_HARD",
                                                             "LLM_BASE_URL")}
        ids = [pid]
    try:
        results = {pid: check(pid, env, args.timeout, args.list) for pid in ids}
    except providers.ProviderError as err:
        print(f"Ошибка: {err}")
        return 1
    if len(results) > 1:
        print("\nСводка: " + ", ".join(f"{pid} {'OK' if ok else 'FAIL'}"
                                       for pid, ok in results.items()))
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
