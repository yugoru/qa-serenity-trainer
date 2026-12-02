"""📈 Оценка — прогон датасетов, отчёты, сравнение «до/после».

RAG — это продукт, и тестировать его нужно как продукт: датасет вопросов —
это тест-кейсы, прогон — регрессия, сравнение прогонов — impact-анализ
изменения настроек.
"""

import csv
import io

import pandas as pd
import streamlit as st
import yaml

from api_client import APIError
from components.common import get_client, show_error, stale_index_banner
from components.icons import page_header

page_header("eval", "Оценка качества")

client = get_client()
stale_index_banner()

# ── выбор датасета ───────────────────────────────────────────────────

st.subheader("Запуск прогона")
try:
    builtin = client.eval_datasets()
except APIError as exc:
    show_error(exc)
    builtin = []

source = st.radio(
    "Датасет", ["Встроенный", "Загрузить свой (YAML/CSV)"], horizontal=True
)

dataset_name = None
cases = None
if source == "Встроенный":
    if builtin:
        dataset_name = st.selectbox("Встроенные датасеты (examples/eval/)", builtin)
    else:
        st.info("Встроенные датасеты не найдены (каталог examples/eval/).")
else:
    uploaded = st.file_uploader("Файл датасета", type=["yaml", "yml", "csv"])
    if uploaded:
        content = uploaded.getvalue().decode("utf-8")
        try:
            if uploaded.name.endswith(".csv"):
                rows = list(csv.DictReader(io.StringIO(content)))
                cases = [
                    {
                        "id": str(r.get("id", i + 1)),
                        "question": r["question"],
                        "expected_keywords": [
                            k.strip() for k in (r.get("expected_keywords") or "").split(";")
                            if k.strip()
                        ],
                        "must_refuse": (r.get("must_refuse") or "").lower()
                        in ("1", "true", "да"),
                    }
                    for i, r in enumerate(rows)
                ]
            else:
                data = yaml.safe_load(content)
                raw_cases = data.get("cases", data) if isinstance(data, dict) else data
                cases = [
                    {
                        "id": str(c.get("id", i + 1)),
                        "question": c["question"],
                        "expected_keywords": c.get("expected_keywords", []) or [],
                        "reference_answer": c.get("reference_answer"),
                        "must_refuse": bool(c.get("must_refuse", False)),
                    }
                    for i, c in enumerate(raw_cases)
                ]
            dataset_name = uploaded.name
            st.success(f"Кейсов в датасете: {len(cases)}")
        except (yaml.YAMLError, KeyError) as exc:
            st.error(f"Не удалось разобрать датасет: {exc}")

run_col1, run_col2 = st.columns([1, 2])
with run_col1:
    try:
        collections = [c["name"] for c in client.list_collections()]
    except APIError:
        collections = []
    collection_choice = st.selectbox("Коллекция", ["— все —", *collections])
    collection = None if collection_choice == "— все —" else collection_choice
with run_col2:
    use_judge = st.checkbox(
        "LLM-as-judge (groundedness)",
        help="Дополнительная оценка: LLM проверяет, подтверждён ли ответ фрагментами. "
             "Требует работающего LLM-провайдера и расходует токены.",
    )

if st.button("▶️ Запустить прогон", type="primary",
             disabled=not (dataset_name or cases)):
    payload = {"collection": collection, "use_llm_judge": use_judge}
    if source == "Встроенный":
        payload["dataset"] = dataset_name
    else:
        payload["cases"] = cases
        payload["dataset_name"] = dataset_name
    try:
        with st.spinner("Гоним датасет через конвейер (каждый вопрос — "
                        "полный цикл поиск+генерация)..."):
            report = client.run_eval(**payload)
        st.session_state["last_eval_report"] = report
        st.success("Прогон завершён")
    except APIError as exc:
        show_error(exc)

# ── отчёт последнего прогона ─────────────────────────────────────────


def render_report(report: dict) -> None:
    summary = report["summary"]
    st.markdown(f"**Датасет:** {report['dataset_name']} · {report['created_at'][:19]}")
    metric_cols = st.columns(5)
    metric_cols[0].metric("Вопросов", summary["total"])
    metric_cols[1].metric("Retrieval hit", _pct(summary["retrieval_hit_rate"]))
    metric_cols[2].metric("Покрытие слов", _pct(summary["keyword_coverage_avg"]))
    metric_cols[3].metric("Точность отказов", _pct(summary["refusal_accuracy"]))
    metric_cols[4].metric("Средняя латентность", f"{summary['avg_latency_ms']:.0f} мс")

    st.caption("Настройки прогона: " + ", ".join(
        f"{k}={v}" for k, v in report.get("settings", {}).items()
    ))
    rows = pd.DataFrame(
        [
            {
                "ID": r["case_id"],
                "Вопрос": r["question"],
                "Ответ": r["answer"][:120],
                "Hit": _mark(r["retrieval_hit"]),
                "Coverage": r["keyword_coverage"],
                "Отказ": _mark(r["refused_correctly"]),
                "мс": r["latency_ms"],
                "Пройден": "✅" if r["passed"] else "❌",
            }
            for r in report["rows"]
        ]
    )
    st.dataframe(rows, use_container_width=True, hide_index=True)
    try:
        markdown = client.export_eval_report(report["run_id"])
        st.download_button("⬇️ Скачать отчёт (Markdown)", markdown,
                           file_name=f"eval-{report['run_id'][:8]}.md")
    except APIError:
        pass


def _pct(value) -> str:
    return "—" if value is None else f"{value * 100:.0f}%"


def _mark(value) -> str:
    if value is None:
        return "—"
    return "✅" if value else "❌"


if "last_eval_report" in st.session_state:
    st.subheader("Последний прогон")
    render_report(st.session_state["last_eval_report"])

# ── сравнение прогонов «до/после» ────────────────────────────────────

st.divider()
with st.expander("🎯 Автоподбор настроек под ваши документы"):
    st.caption(
        "Цикл «мутация → замер → оставить/откатить»: система перебирает "
        "настройки (chunk_size, режим поиска, top_k…), гоняет выбранный "
        "датасет после каждого изменения и оставляет только улучшения. "
        "Датасет замораживается на весь цикл. ⚠️ Каждый эксперимент — "
        "полный прогон датасета (и переиндексация для части параметров): "
        "это время и деньги на API."
    )
    tune_col1, tune_col2, tune_col3 = st.columns([1.4, 1.2, 1])
    with tune_col1:
        tune_dataset = st.selectbox("Датасет-мерило", builtin or ["—"],
                                    key="tune_dataset")
    with tune_col2:
        tune_collection_choice = st.selectbox(
            "Коллекция", ["— все —", *collections], key="tune_collection")
        tune_collection = (None if tune_collection_choice == "— все —"
                           else tune_collection_choice)
    with tune_col3:
        tune_budget = st.slider("Бюджет экспериментов", 2, 20, 8)

    if st.button("🎯 Запустить автоподбор", disabled=not builtin):
        try:
            st.session_state["autotune_task"] = client.start_autotune(
                tune_dataset, tune_collection, tune_budget)
        except APIError as exc:
            show_error(exc)

    tune_task = st.session_state.get("autotune_task")
    if tune_task:
        import time as _time
        status_box = st.empty()
        table_box = st.empty()
        while True:
            try:
                tp = client.autotune_progress(tune_task)
            except APIError as exc:
                show_error(exc)
                st.session_state.pop("autotune_task", None)
                break
            with status_box.container():
                st.markdown(f"**{tp['stage'] or 'запуск'}** · базовый балл: "
                            f"`{tp['baseline_score']}` → лучший: "
                            f"`{tp['best_score']}`")
            if tp["experiments"]:
                table_box.dataframe(pd.DataFrame([
                    {"Параметр": e["param"], "Значение": str(e["value"]),
                     "Балл": e["score"],
                     "Решение": "✅ оставлено" if e["kept"] else "↩️ откат",
                     "Ошибка": e["error"] or ""}
                    for e in tp["experiments"]
                ]), use_container_width=True, hide_index=True)
            if tp["status"] in ("done", "error"):
                st.session_state.pop("autotune_task", None)
                if tp["status"] == "done":
                    st.success(
                        f"Готово: балл {tp['baseline_score']} → {tp['best_score']}. "
                        "Лучшие настройки уже применены и сохранены "
                        "(посмотреть — в Настройках)."
                    )
                else:
                    show_error(APIError(tp["error"] or "Автоподбор прерван"))
                break
            _time.sleep(3)

st.divider()
st.subheader("Сравнение прогонов «до/после»")
st.caption("Учебный сценарий: поменяли chunk_size → переиндексировали → "
           "прогнали датасет ещё раз → сравнили метрики.")

try:
    reports = client.eval_reports()
except APIError as exc:
    show_error(exc)
    reports = []

if len(reports) < 2:
    st.info("Нужно минимум два прогона. Запустите датасет, поменяйте настройки "
            "(например chunk_size в ⚙️ Настройках), переиндексируйте и запустите снова.")
else:
    labels = {
        f"{r['dataset_name']} · {r['created_at'][:19]} · {r['run_id'][:8]}": r["run_id"]
        for r in reports
    }
    col_a, col_b = st.columns(2)
    with col_a:
        run_a = st.selectbox("Прогон А (до)", list(labels), index=len(labels) - 1)
    with col_b:
        run_b = st.selectbox("Прогон Б (после)", list(labels), index=0)

    if run_a and run_b:
        try:
            report_a = client.eval_report(labels[run_a])
            report_b = client.eval_report(labels[run_b])
        except APIError as exc:
            show_error(exc)
            st.stop()
        metrics = [
            ("Retrieval hit rate", "retrieval_hit_rate"),
            ("Покрытие ключевых слов", "keyword_coverage_avg"),
            ("Точность отказов", "refusal_accuracy"),
            ("Доля пройденных", "passed_rate"),
            ("Средняя латентность, мс", "avg_latency_ms"),
        ]
        comparison = []
        for title, key in metrics:
            a, b = report_a["summary"].get(key), report_b["summary"].get(key)
            delta = None if a is None or b is None else round(b - a, 3)
            comparison.append({"Метрика": title, "А (до)": a, "Б (после)": b,
                               "Δ": delta})
        st.dataframe(pd.DataFrame(comparison), use_container_width=True,
                     hide_index=True)
        settings_a = report_a.get("settings", {})
        settings_b = report_b.get("settings", {})
        changed = {k for k in settings_a if settings_a.get(k) != settings_b.get(k)}
        if changed:
            st.caption("Изменённые настройки между прогонами: " + ", ".join(
                f"{k}: {settings_a.get(k)} → {settings_b.get(k)}" for k in sorted(changed)
            ))
