"""Сравнение двух eval-отчётов "до/после".

Одна реализация на всех: страница Eval в UI и команда
`knowledge eval compare` вызывают одну и ту же функцию. Модуль без
зависимостей, чтобы CLI и UI могли импортировать его без ML-стека.
"""

from __future__ import annotations

from typing import Any

# (название, ключ в summary, больше - лучше)
METRICS: list[tuple[str, str, bool | None]] = [
    ("Retrieval hit rate", "retrieval_hit_rate", True),
    ("Покрытие ключевых слов", "keyword_coverage_avg", True),
    ("Точность отказов", "refusal_accuracy", True),
    ("Доля пройденных", "passed_rate", True),
    ("Средняя латентность, мс", "avg_latency_ms", None),
    ("Токены prompt", "total_prompt_tokens", None),
    ("Токены completion", "total_completion_tokens", None),
    ("Стоимость, USD", "total_cost_usd", None),
]


def compare_reports(before: dict[str, Any], after: dict[str, Any],
                    max_drop: float = 0.05) -> dict[str, Any]:
    """Сравнить два отчёта.

    Метрика качества (hit rate, покрытие, точность отказов, доля пройденных)
    "просела", если упала больше чем на max_drop. Латентность и расход
    только показываются.
    """
    metrics = []
    for title, key, higher_better in METRICS:
        a = (before.get("summary") or {}).get(key)
        b = (after.get("summary") or {}).get(key)
        delta = None if a is None or b is None else round(b - a, 3)
        dropped = bool(higher_better and delta is not None and -delta > max_drop + 1e-9)
        metrics.append({"title": title, "key": key, "before": a, "after": b,
                        "delta": delta, "dropped": dropped})

    rows_a = {r["case_id"]: r for r in before.get("rows") or []}
    rows_b = {r["case_id"]: r for r in after.get("rows") or []}
    common = [c for c in rows_a if c in rows_b]
    broken = [c for c in common if rows_a[c]["passed"] and not rows_b[c]["passed"]]
    fixed = [c for c in common if not rows_a[c]["passed"] and rows_b[c]["passed"]]

    sa, sb = before.get("settings") or {}, after.get("settings") or {}
    changed = {k: (sa.get(k), sb.get(k)) for k in sorted(set(sa) | set(sb))
               if sa.get(k) != sb.get(k)}

    return {
        "metrics": metrics,
        "broken": broken,
        "fixed": fixed,
        "only_before": [c for c in rows_a if c not in rows_b],
        "only_after": [c for c in rows_b if c not in rows_a],
        "settings_changed": changed,
        "max_drop": max_drop,
        "regressed": any(m["dropped"] for m in metrics),
    }
