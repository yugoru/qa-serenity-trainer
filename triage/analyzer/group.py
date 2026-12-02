"""Стадия group и всё, что считается детерминированно по отпечаткам.

Два отпечатка:
- failure_fingerprint(f) - "это то же самое падение?": тест + класс
  исключения + нормализованная первая строка сообщения. Не зависит от модели:
  по нему работают кэш вердиктов и сравнение прогонов;
- incident_key(f, v) - "одна первопричина?": категория вердикта +
  нормализованная первая строка сообщения. Падения разных тестов с одной
  причиной (сломанная фикстура, лежащий сервис) склеиваются в один инцидент.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from analyzer.parse import Failure, load_report
from analyzer.schema import Verdict

_VOLATILE = [
    (re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I), "UUID"),
    (re.compile(r"0x[0-9a-f]+", re.I), "ADDR"),
    (re.compile(r"\b[0-9a-f]{8,}\b", re.I), "HEX"),
    (re.compile(r"\d{4}-\d{2}-\d{2}[T ][\d:.]+Z?"), "TS"),
    (re.compile(r"\d+"), "N"),
    (re.compile(r"\s+"), " "),
]


def normalize(line: str) -> str:
    """Убрать из строки то, что меняется от прогона к прогону: id, время, числа."""
    line = line.lower()
    for regex, repl in _VOLATILE:
        line = regex.sub(repl, line)
    return line.strip()[:160]


def first_line(f: Failure) -> str:
    text = f.message or f.trace
    return text.strip().splitlines()[0] if text.strip() else ""


def _sha(*parts: str) -> str:
    return hashlib.sha1("\x1f".join(parts).encode("utf-8")).hexdigest()


def failure_fingerprint(f: Failure) -> str:
    return _sha(f.test, f.error_type, normalize(first_line(f)))[:16]


def incident_key(f: Failure, v: Verdict) -> str:
    return f"{v.category.value}|{normalize(first_line(f))[:120]}"


def incident_id(key: str) -> str:
    return "INC-" + _sha(key)[:8]


def group(failures: list[Failure], verdicts: list[Verdict]) -> dict[str, dict]:
    """{incident_id: {"verdict": первый вердикт, "tests": [...], "key": ...}}."""
    groups: dict[str, dict] = {}
    for f, v in zip(failures, verdicts, strict=True):
        key = incident_key(f, v)
        groups.setdefault(incident_id(key), {"verdict": v, "tests": [], "key": key})
        groups[incident_id(key)]["tests"].append(f.test)
    return groups


# ── сравнение двух прогонов ──────────────────────────────────────────


@dataclass
class RunSnapshot:
    """Падения одного прогона: fingerprint -> {test, message, category?}."""

    source: str
    items: dict[str, dict] = field(default_factory=dict)


def snapshot(path: Path) -> RunSnapshot:
    """Отчёт (junit/allure) или verdicts.json прошлого триажа."""
    if path.is_file() and path.suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        items = {}
        for row in data:
            if "fingerprint" not in row:
                raise ValueError(f"{path}: в вердиктах нет поля fingerprint "
                                 "(файл сделан старой версией триажа?)")
            items[row["fingerprint"]] = {"test": row["test"], "category": row.get("category"),
                                         "message": row.get("root_cause", "")}
        return RunSnapshot(str(path), items)
    _, failures = load_report(path)
    return RunSnapshot(str(path), {
        failure_fingerprint(f): {"test": f.test, "message": first_line(f), "category": None}
        for f in failures
    })


def compare(old: RunSnapshot, new: RunSnapshot) -> dict:
    """new / fixed / recurring по отпечаткам падений."""
    old_keys, new_keys = set(old.items), set(new.items)
    old_tests = {item["test"] for item in old.items.values()}

    def rows(keys: set[str], source: RunSnapshot) -> list[dict]:
        return sorted(({"fingerprint": k, **source.items[k]} for k in keys),
                      key=lambda r: r["test"])

    result = {
        "old": old.source,
        "new_run": new.source,
        "new": rows(new_keys - old_keys, new),
        "fixed": rows(old_keys - new_keys, old),
        "recurring": rows(new_keys & old_keys, new),
    }
    for row in result["new"]:
        row["failed_before_differently"] = row["test"] in old_tests
    return result


def compare_markdown(result: dict) -> str:
    lines = [
        "# Сравнение прогонов",
        "",
        f"- было: `{result['old']}`",
        f"- стало: `{result['new_run']}`",
        "",
        f"Новые падения: **{len(result['new'])}**, починилось: **{len(result['fixed'])}**, "
        f"повторяются: **{len(result['recurring'])}**",
    ]
    titles = {"new": "Новые падения", "fixed": "Починилось", "recurring": "Повторяются"}
    for key, title in titles.items():
        lines += ["", f"## {title} ({len(result[key])})", ""]
        if not result[key]:
            lines.append("- нет")
        for row in result[key]:
            note = (" (раньше падал с другой ошибкой)"
                    if row.get("failed_before_differently") else "")
            category = f" [{row['category']}]" if row.get("category") else ""
            lines.append(f"- `{row['test']}`{category}{note}: {row['message'][:140]}")
    return "\n".join(lines) + "\n"
