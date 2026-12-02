"""Eval - прогон наборов вопросов, отчёты с метриками и стоимостью, сравнение прогонов."""

import csv
import io

import pandas as pd
import streamlit as st
import yaml

from api_client import APIError
from components.common import get_client, show_error, stale_index_banner
from components.icons import page_header

page_header("eval", "Eval")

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
        dataset_name = st.selectbox("Наборы из каталога EVAL_DIR", builtin)
    else:
        st.info("Наборы не найдены: проверьте EVAL_DIR backend (по умолчанию eval/).")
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

run_col1, _ = st.columns([1, 2])
with run_col1:
    try:
        collections = [c["name"] for c in client.list_collections()]
    except APIError:
        collections = []
    collection_choice = st.selectbox("Коллекция", ["— все —", *collections])
    collection = None if collection_choice == "— все —" else collection_choice

if st.button("▶️ Запустить прогон", type="primary",
             disabled=not (dataset_name or cases)):
    payload = {"collection": collection}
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
    quality = st.columns(4)
    quality[0].metric("Вопросов", summary["total"])
    quality[1].metric("Retrieval hit", _pct(summary["retrieval_hit_rate"]))
    quality[2].metric("Покрытие слов", _pct(summary["keyword_coverage_avg"]))
    quality[3].metric("Точность отказов", _pct(summary["refusal_accuracy"]))
    spend = st.columns(4)
    spend[0].metric("Пройдено", _pct(summary["passed_rate"]))
    spend[1].metric("Латентность", f"{summary['avg_latency_ms']:.0f} мс")
    tokens = summary.get("total_prompt_tokens", 0) + summary.get("total_completion_tokens", 0)
    spend[2].metric("Токены", f"{tokens}")
    cost = summary.get("total_cost_usd")
    spend[3].metric(
        "Стоимость", "-" if cost is None else f"${cost:.4f}",
        help=None if summary.get("cost_complete", True)
        else "Часть моделей отсутствует в таблице цен config/prices.yaml",
    )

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
                "Токены": (r.get("prompt_tokens") or 0) + (r.get("completion_tokens") or 0),
                "USD": r.get("cost_usd"),
                "Пройден": "✅" if r["passed"] else "❌",
                "trace": r.get("trace_id") or "",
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
st.subheader("Сравнение прогонов «до/после»")
st.caption("Два сохранённых прогона рядом: метрики и расход.")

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
            ("Токены prompt", "total_prompt_tokens"),
            ("Токены completion", "total_completion_tokens"),
            ("Стоимость, USD", "total_cost_usd"),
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
