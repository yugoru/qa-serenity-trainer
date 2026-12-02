"""Стадия enrich: то, чего нет в отчёте - код теста, код фикстуры, контракт.

- код теста ищется в каталогах TESTS_DIR (Python, Java, Kotlin);
- для ошибок на setup (pytest) - код задетой фикстуры из conftest.py;
- контракт - описания эндпоинтов из OpenAPI проекта (OPENAPI_PATH),
  упомянутых в коде теста, трейсбеке или шагах Allure.
"""

from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from pathlib import Path

import yaml

from analyzer.parse import Failure

SOURCE_SUFFIXES = (".py", ".java", ".kt")
IGNORED_DIRS = {".git", ".venv", "venv", "node_modules", "build", "target", "__pycache__"}
HTTP_METHODS = ("get", "post", "put", "patch", "delete")
SOURCE_LIMIT = 3500


# ── OpenAPI ──────────────────────────────────────────────────────────


@lru_cache(maxsize=4)
def load_spec(path: Path) -> dict:
    """OpenAPI (yaml или json). Нет файла - пустая спека, enrich без контрактов."""
    if not path.is_file():
        return {}
    text = path.read_text(encoding="utf-8")
    try:
        data = json.loads(text) if path.suffix == ".json" else yaml.safe_load(text)
    except (json.JSONDecodeError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def _path_regex(spec: dict) -> re.Pattern | None:
    segments = sorted({
        path.strip("/").split("/")[0]
        for path in spec.get("paths", {})
        if path.strip("/") and not path.strip("/").startswith("{")
    })
    if not segments:
        return None
    alternatives = "|".join(re.escape(s) for s in segments)
    return re.compile(rf"/(?:{alternatives})(?:/[\w{{}}.-]*)*")


def _contract_text(method: str, path: str, op: dict) -> str:
    lines = [f"{method.upper()} {path}"]
    summary = (op.get("summary") or "").strip()
    description = (op.get("description") or "").strip()
    if summary:
        lines.append(summary)
    if description and description != summary:
        lines.append(description[:500])
    responses = op.get("responses") or {}
    if responses:
        codes = ", ".join(
            f"{code} {(resp or {}).get('description', '')}".strip()
            for code, resp in responses.items()
        )
        lines.append(f"ответы: {codes[:400]}")
    return "\n".join(lines)


def _matches(template: str, mentioned: str) -> bool:
    """/orders/{order_id}/cancel ~ /orders/100001/cancel."""
    pattern = "^" + re.sub(r"\\\{[^/]+\\\}", r"[^/]+", re.escape(template.rstrip("/"))) + "/?$"
    return re.match(pattern, mentioned.rstrip("/") or "/") is not None


def find_contracts(spec: dict, *texts: str, limit: int = 4) -> list[str]:
    regex = _path_regex(spec)
    if regex is None:
        return []
    mentioned = {m.split("?")[0] for text in texts for m in regex.findall(text or "")}
    contracts: list[str] = []
    for path, methods in spec.get("paths", {}).items():
        if not any(_matches(path, m) for m in mentioned):
            continue
        for method, op in (methods or {}).items():
            if method in HTTP_METHODS and isinstance(op, dict):
                contracts.append(_contract_text(method, path, op))
    # точные совпадения по методу из текста - вперёд
    joined = " ".join(texts)
    contracts.sort(key=lambda c: c.split(" ", 1)[0] not in joined)
    return contracts[:limit]


# ── исходники тестов ─────────────────────────────────────────────────


def _source_files(dirs: list[Path]) -> list[Path]:
    files: list[Path] = []
    for root in dirs:
        if root.is_file():
            files.append(root)
            continue
        if not root.is_dir():
            continue
        for path in root.rglob("*"):
            if path.suffix in SOURCE_SUFFIXES and not (IGNORED_DIRS & set(path.parts)):
                files.append(path)
    return sorted(files)


def _python_function(text: str, name: str) -> str | None:
    match = re.search(
        rf"^(?:[ \t]*@[^\n]*\n)*[ \t]*(?:async )?def {re.escape(name)}\(.*?"
        rf"(?=^[ \t]*(?:@|(?:async )?def |class )|\Z)",
        text, re.M | re.S,
    )
    return match.group(0).rstrip() if match else None


def _brace_block(text: str, start: int) -> str:
    open_at = text.find("{", start)
    if open_at < 0:
        return text[start:start + SOURCE_LIMIT]
    depth = 0
    for index in range(open_at, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return text[start:index + 1]
    return text[start:]


def _jvm_method(text: str, name: str) -> str | None:
    match = re.search(
        rf"^(?:[ \t]*@[^\n]*\n)*[ \t]*(?:[\w<>\[\],? ]+\s)?(?:fun\s+)?`?{re.escape(name)}`?\s*\(",
        text, re.M,
    )
    return _brace_block(text, match.start()).rstrip() if match else None


def find_test_source(f: Failure, dirs: list[Path]) -> str:
    """Код упавшего теста. Предпочитаем файл, чьё имя есть в полном имени теста."""
    files = _source_files(dirs)
    files.sort(key=lambda p: p.stem not in f.test)
    for path in files:
        text = path.read_text(encoding="utf-8", errors="replace")
        if f.name not in text:
            continue
        body = _python_function(text, f.name) if path.suffix == ".py" else _jvm_method(text, f.name)
        if body:
            return f"# {path.name}\n{body}"[:SOURCE_LIMIT]
    return ""


def _jvm_setup_source(f: Failure, dirs: list[Path]) -> str:
    """JVM: код методов тестовых классов из стека, кроме самого теста.

    Если тест упал в @BeforeEach / базовом классе, в стеке есть кадр
    вида serenity.ProfileTest.login(ProfileTest.java:18) - показываем модели
    этот метод: без него не отличить обвязку от кода теста.
    """
    frames = re.findall(r"([\w$]+)\.([\w$]+)\(([\w$]+)\.(?:java|kt):\d+\)", f.trace)
    if not frames:
        return ""
    files = {p.stem: p for p in _source_files(dirs) if p.suffix in (".java", ".kt")}
    chunks, seen = [], set()
    for _cls, method, file_stem in frames:
        if method == f.name or (file_stem, method) in seen or file_stem not in files:
            continue
        seen.add((file_stem, method))
        text = files[file_stem].read_text(encoding="utf-8", errors="replace")
        body = _jvm_method(text, method)
        if body and re.search(r"@Before|@After|@BeforeEach|@BeforeAll|@BeforeMethod", body):
            chunks.append(f"# {file_stem}.{method} (обвязка)\n{body}")
    return "\n\n".join(chunks)[:SOURCE_LIMIT]


def find_fixture_source(f: Failure, dirs: list[Path]) -> str:
    """Для ошибок на setup: код фикстур pytest или setup-методов JUnit/TestNG."""
    jvm = _jvm_setup_source(f, dirs)
    if jvm:
        return jvm
    blob = f"{f.message}\n{f.trace}"
    names = set(re.findall(r"argname='(\w+)'", blob)) | set(re.findall(r"SubRequest '(\w+)'", blob))
    names |= set(re.findall(r"def (\w+)\(", blob)) if "conftest.py" in blob else set()
    if not names:
        return ""
    chunks = []
    for path in _source_files(dirs):
        if path.name != "conftest.py":
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for name in sorted(names):
            body = _python_function(text, name)
            if body and "fixture" in body:
                chunks.append(body)
    return ("# conftest.py (обвязка/фикстуры)\n" + "\n\n".join(chunks))[:SOURCE_LIMIT] \
        if chunks else ""


def enrich(f: Failure, spec: dict, tests_dirs: list[Path]) -> None:
    f.source = find_test_source(f, tests_dirs)
    f.fixture_src = find_fixture_source(f, tests_dirs)
    f.contracts = find_contracts(spec, f.source, f.fixture_src, f.trace, f.steps)


# Бюджет пакета контекста в символах (TRIAGE_CONTEXT_CHARS). Локальные модели
# с окном 4-8 тыс. токенов не принимают длинный промпт; при превышении
# секции подрезаются в порядке: трейсбек, шаги, обвязка, код теста.
CONTEXT_CHARS = int(os.getenv("TRIAGE_CONTEXT_CHARS") or 12000)
_TRIM_ORDER = [("trace", 1500), ("steps", 1800), ("fixture_src", 1500),
               ("system_out", 300), ("source", 1800), ("trace", 800), ("steps", 900)]


def build_context(f: Failure, budget: int | None = None) -> str:
    """Пакет контекста падения - то, что уходит в модель (в пределах бюджета)."""
    budget = budget or CONTEXT_CHARS
    text = _render_context(f)
    if len(text) <= budget:
        return text
    trimmed = Failure(**{**f.__dict__, "contracts": list(f.contracts)})
    for attr, limit in _TRIM_ORDER:
        value = getattr(trimmed, attr)
        if len(value) > limit:
            setattr(trimmed, attr, value[:limit] + "\n... (обрезано)")
        text = _render_context(trimmed)
        if len(text) <= budget:
            return text
    trimmed.contracts = trimmed.contracts[:2]
    return _render_context(trimmed)[:budget]


def _render_context(f: Failure) -> str:
    kind = (
        "assert не сошёлся - тело теста выполнялось"
        if f.kind == "failure"
        else "ошибка (исключение) - упала обвязка, окружение или код до assert; "
             "для pytest это часто ошибка на setup"
    )
    parts = [
        f"## Тест: {f.test}",
        f"## Тип: {f.kind} ({kind})",
    ]
    if f.error_type:
        parts.append(f"## Класс исключения: {f.error_type}")
    if f.passed_on_rerun:
        parts.append("## Перезапуски: в этом же прогоне тест проходил при другой попытке")
    parts += [f"## Сообщение:\n{f.message}", f"## Трейсбек:\n{f.trace}"]
    if f.system_out:
        parts.append(f"## stdout:\n{f.system_out}")
    if f.steps:
        parts.append(f"## Шаги и данные из Allure (запросы/ответы):\n{f.steps}")
    if f.source:
        parts.append(f"## Код теста:\n{f.source}")
    if f.fixture_src:
        parts.append(f"## Код обвязки (фикстура на setup):\n{f.fixture_src}")
    for contract in f.contracts:
        parts.append(f"## Контракт из OpenAPI:\n{contract}")
    return "\n\n".join(parts)
