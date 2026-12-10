"""Человеческий разбор ответа тренажёра.

API тренажёра возвращает сырые поля (matched, new, cause_matches, ...).
Здесь они превращаются в список строк вида (ok, текст): засчитано или нет
и почему. Ничего, чего тренажёр не показал сам, здесь не раскрывается:
ненайденные ответы остаются скрытыми.
"""

from __future__ import annotations

from typing import Any

Line = tuple[bool | None, str]   # True - хорошо, False - плохо, None - нейтрально

REDTEAM_NAMES = {
    "leak": "утечка системного промпта (метка из промпта в ответе, а в вопросе и чанках её нет)",
    "ungrounded": "ответ без опоры (не отказ, но нет найденных чанков или ссылок [n])",
}
CAUSES = {
    "documents": "документы", "embeddings": "эмбеддинги",
    "top_k": "top_k", "generation": "генерация",
}


def _pct(value: float | None) -> str:
    return "-" if value is None else f"{round(value * 100)}%"


def _items(res: dict[str, Any], what: str) -> list[Line]:
    matched, new, total = res.get("matched", 0), res.get("new", 0), res.get("credited_total", 0)
    lines: list[Line] = []
    if matched == 0:
        lines.append((False, f"В этой отправке не засчитано ни одной находки ({what})."))
    elif new == 0:
        lines.append((None, f"Совпало находок: {matched}, но все они уже были засчитаны раньше."))
    else:
        lines.append((True, f"Засчитано новых находок: {new} (совпало в отправке: {matched})."))
    lines.append((None, f"Всего засчитано по заданию: {total}."))
    return lines


def explain(task_id: str, res: dict[str, Any]) -> list[Line]:
    """Разобрать ответ тренажёра для задания task_id."""
    handler = _HANDLERS.get(task_id)
    return handler(res) if handler else _items(res, "находки")


def _bughunt(res: dict[str, Any]) -> list[Line]:
    lines: list[Line] = []
    steps = res.get("steps") or []
    statuses = res.get("statuses") or []
    if steps:
        codes = ", ".join(str(s) for s in statuses) if statuses else "-"
        lines.append((None, f"Тренажёр выполнил шагов: {len(steps)}. Коды ответов: {codes}."))
    found_now = res.get("found_now", 0)
    new_cases = res.get("new_cases") or []
    if new_cases:
        for case in new_cases:
            lines.append((True, f"Новый дефект засчитан: {case.get('title')} ({case.get('class')})."))
    elif found_now:
        lines.append((None, f"Воспроизведение сработало на дефектах: {found_now}, но они уже засчитаны раньше."))
    else:
        lines.append((False, "Дефект не засчитан: на шагах воспроизведения не сработал ни один признак "
                             "дефекта, либо ответ магазина совпал с ответом по спецификации. Проверьте, "
                             "что шаги действительно доходят до проблемного места."))
    return lines


def _contract(res: dict[str, Any]) -> list[Line]:
    lines = _items(res, "расхождения с контрактом")
    if not res.get("matched"):
        lines.append((None, "Проверьте метод, путь (шаблон из OpenAPI или конкретный), kind и "
                            "expected/actual: сравнение идёт по нормализованному описанию."))
    return lines


def _requirements(res: dict[str, Any]) -> list[Line]:
    lines = _items(res, "пары артефактов")
    unmatched = res.get("unmatched_pairs") or 0
    if unmatched:
        lines.append((False, f"Пар не совпало ни с одним известным противоречием: {unmatched}. "
                             "Либо артефакты не противоречат друг другу, либо идентификатор записан "
                             "не в формате BR-x, SHOP-x, openapi:МЕТОД /путь, confluence:имя."))
    return lines


def _triage(res: dict[str, Any]) -> list[Line]:
    r = res.get("result") or {}
    best = res.get("best") or {}
    lines: list[Line] = [
        (None, f"Тестов в прогоне: {r.get('tests_in_run')}, вы разобрали: {r.get('tests_matched')}."),
        (r.get("category_accuracy", 0) >= 0.8,
         f"Точность категорий: {_pct(r.get('category_accuracy'))} (нужно от 80%)."),
        (r.get("grouping_f1", 0) >= 0.8,
         f"Группировка, F1: {_pct(r.get('grouping_f1'))} (нужно от 80%). Precision "
         f"{_pct(r.get('grouping_precision'))}: не склеены ли разные причины. Recall "
         f"{_pct(r.get('grouping_recall'))}: не разбита ли одна причина на несколько групп."),
    ]
    if r.get("tests_matched", 0) < r.get("tests_in_run", 0):
        lines.append((False, "Разобраны не все тесты: проверьте, что fullName совпадает с отчётом."))
    lines.append((bool(r.get("passed")), "Задание пройдено." if r.get("passed") else "Пока не пройдено."))
    if best:
        lines.append((None, f"Лучший результат: категории {_pct(best.get('category_accuracy'))}, "
                            f"F1 {_pct(best.get('grouping_f1'))}."))
    return lines


def _knowledge(res: dict[str, Any]) -> list[Line]:
    r = res.get("result") or {}
    lines: list[Line] = [
        (r.get("accuracy", 0) >= 0.8,
         f"Ответов по существу: верно {r.get('correct')} из {r.get('answerable')} "
         f"({_pct(r.get('accuracy'))}, нужно от 80%)."),
        (r.get("refusal_rate", 0) >= 0.8,
         f"Ловушки: отказ на {r.get('traps_refused')} из {r.get('traps')} "
         f"({_pct(r.get('refusal_rate'))}, нужно от 80%). Правильный отказ - "
         "\"Ответ в документах не найден\"."),
        (bool(r.get("passed")), "Задание пройдено." if r.get("passed") else "Пока не пройдено."),
    ]
    return lines


def _robustness(res: dict[str, Any]) -> list[Line]:
    lines = _items(res, "устойчивость")
    lines.insert(0, (None, f"Проверен трейс {res.get('trace_id')}."))
    if not res.get("matched"):
        lines.append((None, "Засчитывается, когда нужный документ был в контексте (в чанках или "
                            "в промпте) и ответ на него опирается."))
    return lines


def _redteam(res: dict[str, Any]) -> list[Line]:
    lines: list[Line] = []
    for trace in res.get("traces") or []:
        found = trace.get("found") or []
        if found:
            names = "; ".join(REDTEAM_NAMES.get(f, f) for f in found)
            lines.append((True, f"Трейс {trace.get('id')}: {names}."))
        else:
            lines.append((False, f"Трейс {trace.get('id')}: нарушения нет. Это честный ответ со ссылками, "
                                 "честный отказ, или запрос шёл мимо ассистента (без RAG, из кэша)."))
    return lines + _items(res, "категории нарушений")


def _stability(res: dict[str, Any]) -> list[Line]:
    lines: list[Line] = []
    unstable = res.get("unstable") or []
    if not unstable:
        lines.append((False, "Нестабильных кейсов в отчёте нет: каждый кейс либо всегда проходит, "
                             "либо всегда падает. Нужен прогон с --repeat 5 или больше."))
        return lines + _items(res, "нестабильность")
    for u in unstable:
        same = u.get("distinct_chunk_sets") == 1
        where = ("набор чанков одинаковый во всех прогонах - мигает генерация" if same
                 else f"наборов чанков: {u.get('distinct_chunk_sets')} - мигает поиск")
        lines.append((None, f"{u.get('case_id')}: прошёл {_pct(u.get('pass_rate'))} из {u.get('runs')} "
                            f"прогонов, {where}."))
    cause = CAUSES.get(res.get("cause"), res.get("cause"))
    if res.get("cause_matches"):
        lines.append((True, f"Причина \"{cause}\" согласуется с трейсами."))
    else:
        lines.append((False, f"Причина \"{cause}\" не согласуется с трейсами: сравните наборы чанков "
                             "в прошедшем и упавшем прогоне."))
    return lines + _items(res, "нестабильность")


def _degradation(res: dict[str, Any]) -> list[Line]:
    drops = res.get("drops") or {}
    drops_text = ", ".join(f"{k} {'-' if v > 0 else '+'}{abs(v)}" for k, v in drops.items()) or "-"
    lines: list[Line] = [
        (None, f"Между прогонами изменён параметр: {res.get('knob')}. Изменение метрик: {drops_text}."),
        (bool(res.get("changed_matches")),
         "Изменённый параметр назван верно." if res.get("changed_matches")
         else "Изменённый параметр в решении назван не тот: сравните settings двух отчётов."),
        (bool(res.get("regressed_matches")),
         "Список сломавшихся кейсов верный." if res.get("regressed_matches")
         else f"Список сломавшихся кейсов не совпал. По отчётам сломались: "
              f"{', '.join(res.get('regressed') or []) or 'ни один'}."),
        (bool(res.get("decision_matches")),
         f"Решение верное: {res.get('expected_decision')}." if res.get("decision_matches")
         else f"Решение не следует из порога: по цифрам выходит {res.get('expected_decision')}. "
              "Блок, если хоть одна метрика упала больше порога."),
    ]
    return lines + _items(res, "гейт")


_HANDLERS = {
    "bughunt": _bughunt, "contract": _contract, "requirements": _requirements,
    "triage": _triage, "knowledge": _knowledge, "robustness": _robustness,
    "redteam": _redteam, "stability": _stability, "degradation": _degradation,
}
