"""Стадия parse: падения из junit.xml или allure-results.

Поддерживаемые входы:
- один junit.xml (pytest --junitxml, Maven surefire, Gradle) - <testsuite>
  или <testsuites>;
- каталог с junit-файлами: build/test-results/test (Gradle),
  target/surefire-reports (Maven) - читаются все *.xml с <testcase>;
- каталог allure-results любого языка (allure-pytest, allure-junit5,
  allure-testng, allure-playwright...): *-result.json + вложения.

Имя теста: для Allure - fullName (как в отчёте Allure), для JUnit -
"classname.name". Перезапуски в allure-results (один historyId,
несколько результатов) сворачиваются: берётся последний упавший,
а факт "в этом же прогоне тест проходил" сохраняется - это улика flaky.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

MESSAGE_LIMIT = 600
TRACE_LIMIT = 4000
STEPS_LIMIT = 3500


class ReportError(RuntimeError):
    """Отчёт не найден или не читается."""


@dataclass
class Failure:
    test: str                 # полное имя теста (allure fullName / classname.name)
    name: str                 # короткое имя (метод/функция)
    kind: str                 # "failure" (assert) | "error" (исключение, setup)
    message: str
    trace: str
    error_type: str = ""      # класс исключения, если известен
    system_out: str = ""
    steps: str = ""           # шаги и вложения Allure
    passed_on_rerun: bool = False
    source: str = ""          # код теста (enrich)
    fixture_src: str = ""     # код фикстуры (enrich, ошибки на setup)
    contracts: list[str] = field(default_factory=list)  # контракты из OpenAPI (enrich)


def detect_format(path: Path) -> str:
    """"allure" | "junit" по содержимому пути."""
    if path.is_file():
        return "junit"
    if any(path.glob("*-result.json")):
        return "allure"
    if any(path.glob("*.xml")):
        return "junit"
    raise ReportError(
        f"В {path} нет ни *-result.json (Allure), ни *.xml (JUnit)."
    )


def load_report(path: Path) -> tuple[str, list[Failure]]:
    if not path.exists():
        raise ReportError(f"Отчёт не найден: {path}")
    fmt = detect_format(path)
    return fmt, (parse_allure(path) if fmt == "allure" else parse_junit(path))


# ── JUnit ────────────────────────────────────────────────────────────


def _short_name(name: str) -> str:
    """test_x[param] / testMethod() / 'testMethod(String)[1]' -> имя метода."""
    name = re.sub(r"\[.*\]$", "", name.strip())
    name = re.sub(r"\(.*\)$", "", name)
    return name.split("#")[-1].split("::")[-1].split(".")[-1] or name


def _jvm_frame_method(classname: str, trace: str) -> str | None:
    """Метод тестового класса из стека JVM: at ...serenity.ProfileTest.login(ProfileTest.java:18).

    Нужен, когда в junit.xml вместо имени метода - @DisplayName. Берётся верхний
    кадр тестового класса: это метод, где случилось падение (тест или @BeforeEach).
    """
    if not classname:
        return None
    match = re.search(rf"{re.escape(classname)}\.([\w$]+)\(", trace or "")
    return match.group(1) if match else None


def parse_junit(path: Path) -> list[Failure]:
    files = [path] if path.is_file() else sorted(path.glob("*.xml"))
    failures: list[Failure] = []
    for file in files:
        try:
            root = ET.parse(file).getroot()
        except ET.ParseError as err:
            if path.is_file():
                raise ReportError(f"Не удалось разобрать JUnit-XML {file}: {err}") from err
            continue  # в каталоге отчётов бывают посторонние xml
        suite_out = ""
        for suite in root.iter("testsuite"):
            node = suite.find("system-out")
            if node is not None and node.text:
                suite_out = node.text
        for case in root.iter("testcase"):
            node = case.find("failure")
            kind = "failure"
            if node is None:
                node = case.find("error")
                kind = "error"
            if node is None:
                continue
            classname = case.get("classname", "")
            name = case.get("name", "")
            out = case.find("system-out")
            out_text = out.text if out is not None and out.text else suite_out
            error_type = node.get("type") or ""
            # Gradle/Maven пишут любое исключение в <failure>; assert - только
            # AssertionError/AssertionFailedError и родственники
            if kind == "failure" and error_type and not re.search(
                r"Assert|ComparisonFailure|opentest4j|MultipleFailures", error_type
            ):
                kind = "error"
            message = node.get("message") or ""
            trace = node.text or ""
            if not message and trace:
                message = trace.strip().splitlines()[0]
            short_name = _short_name(name)
            if not short_name.isidentifier():  # @DisplayName вместо имени метода
                short_name = _jvm_frame_method(classname, trace) or short_name
            failures.append(Failure(
                test=f"{classname}.{name}" if classname else name,
                name=short_name,
                kind=kind,
                message=message[:MESSAGE_LIMIT],
                trace=trace[:TRACE_LIMIT],
                error_type=error_type,
                system_out=(out_text or "")[:1000],
            ))
    return failures


# ── Allure ───────────────────────────────────────────────────────────


def _read_attachment(results_dir: Path, source: str) -> str:
    if not source:
        return ""
    path = results_dir / source
    if not path.is_file():
        return ""
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def _flatten_steps(steps: list[dict], results_dir: Path, depth: int = 0) -> list[str]:
    """Дерево шагов Allure -> текст со статусами и телами вложений."""
    marks = {"passed": "+", "failed": "x", "broken": "!", "skipped": "-"}
    lines: list[str] = []
    for step in steps:
        indent = "  " * depth
        lines.append(f"{indent}{marks.get(step.get('status', ''), '*')} {step.get('name', '')}")
        for att in step.get("attachments", []):
            content = _read_attachment(results_dir, att.get("source", ""))
            if content:
                lines.append(f"{indent}    [{att.get('name', 'вложение')}]: {content[:800]}")
        details = step.get("statusDetails") or {}
        if step.get("status") in ("failed", "broken") and details.get("message"):
            lines.append(f"{indent}    ошибка шага: {details['message'][:300]}")
        lines += _flatten_steps(step.get("steps", []), results_dir, depth + 1)
    return lines


def _error_type(message: str, trace: str) -> str:
    for text in (message, trace):
        match = re.search(r"\b([A-Za-z_][\w.]*(?:Error|Exception|Failure|Timeout))\b", text or "")
        if match:
            return match.group(1)
    return ""


def parse_allure(results_dir: Path) -> list[Failure]:
    results: list[dict] = []
    for file in sorted(results_dir.glob("*-result.json")):
        try:
            results.append(json.loads(file.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, OSError):
            continue  # битый результат не роняет разбор

    # Перезапуски: группируем по historyId (или fullName), берём последний результат
    by_test: dict[str, list[dict]] = {}
    for data in results:
        key = data.get("historyId") or data.get("fullName") or data.get("name", "")
        by_test.setdefault(key, []).append(data)

    failures: list[Failure] = []
    for attempts in by_test.values():
        attempts.sort(key=lambda d: d.get("stop") or d.get("start") or 0)
        failed = [d for d in attempts if d.get("status") in ("failed", "broken")]
        if not failed:
            continue
        if attempts[-1].get("status") not in ("failed", "broken"):
            continue  # последний перезапуск прошёл - прогон зелёный по этому тесту
        data = failed[-1]
        passed_before = any(d.get("status") == "passed" for d in attempts)
        details = data.get("statusDetails") or {}
        name = data.get("name", "")
        full = data.get("fullName") or name

        step_lines = _flatten_steps(data.get("steps", []), results_dir)
        for att in data.get("attachments", []):
            content = _read_attachment(results_dir, att.get("source", ""))
            if content:
                step_lines.append(f"[{att.get('name', 'вложение')}]: {content[:800]}")
        params = ", ".join(f"{p.get('name')}={p.get('value')}" for p in data.get("parameters", []))
        if params:
            step_lines.insert(0, f"параметры теста: {params}")
        message = details.get("message") or ""
        trace = details.get("trace") or ""
        failures.append(Failure(
            test=full,
            name=_short_name(full or name),
            # allure: failed = не сошёлся assert, broken = исключение до/вне assert
            kind="failure" if data.get("status") == "failed" else "error",
            message=message[:MESSAGE_LIMIT],
            trace=trace[:TRACE_LIMIT],
            error_type=_error_type(message, trace),
            steps="\n".join(step_lines)[:STEPS_LIMIT],
            passed_on_rerun=passed_before,
        ))
    return failures
