"""Трейсы: последние запросы и разбор одного трейса.

Этапы с таймингами, переписанный вопрос, найденные чанки (с путём
документа), финальный промпт целиком, токены и стоимость. Экспорт в JSON -
тот же формат, что у `knowledge trace export <id> --format json`.
"""

import json

import pandas as pd
import streamlit as st

from api_client import APIError
from components.common import get_client, show_error
from components.icons import page_header

page_header("trace", "Трейсы")

client = get_client()

with st.expander("Последние трейсы", expanded=not st.session_state.get("last_trace_id")):
    try:
        recent = client.recent_traces(30)
    except APIError as exc:
        show_error(exc)
        recent = []
    if recent:
        st.dataframe(pd.DataFrame([
            {"ID": t["id"], "Когда": t["created_at"][:19], "Тип": t["kind"],
             "мс": t["total_ms"], "Вопрос": (t["question"] or "")[:90]}
            for t in recent
        ]), use_container_width=True, hide_index=True)
    else:
        st.caption("Трейсов пока нет: задайте вопрос или выполните поиск.")

default_trace = st.session_state.get("last_trace_id", "")
trace_id = st.text_input("ID трейса", value=default_trace,
                         placeholder="из ответа ассистента, генератора, eval или списка выше")

if not trace_id:
    st.stop()

try:
    trace = client.trace(trace_id.strip())
except APIError as exc:
    show_error(exc)
    st.stop()

kind_label = {"ask": "вопрос", "compare": "вопрос + сравнение без RAG",
              "search": "поиск", "generate": "генератор",
              "analysis": "анализ документации"}.get(trace["kind"], trace["kind"])
st.markdown(f"**Тип:** {kind_label} · **Когда:** {trace['created_at'][:19]}")
st.download_button("Экспорт JSON", json.dumps(trace, ensure_ascii=False, indent=2),
                   file_name=f"trace-{trace['id']}.json", mime="application/json")

if trace["question"]:
    st.markdown(f"**Вопрос:** {trace['question']}")
if trace["rewritten_query"] and trace["rewritten_query"] != trace["question"]:
    st.markdown(f"**Переписанный вопрос (с учётом истории):** "
                f"{trace['rewritten_query']}")

# ── этапы конвейера ──────────────────────────────────────────────────

st.subheader("Этапы конвейера")
if trace["stages"]:
    total = sum(s["duration_ms"] for s in trace["stages"])
    rows = [
        {"Этап": s["name"], "Время, мс": round(s["duration_ms"], 1),
         "Детали": ", ".join(f"{k}={v}" for k, v in (s.get("detail") or {}).items()
                             if not isinstance(v, dict | list))}
        for s in trace["stages"]
    ]
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    st.caption(f"Итого: {total:.1f} мс")
else:
    st.caption("Этапы не записаны.")

# ── параметры и usage ────────────────────────────────────────────────

col1, col2 = st.columns(2)
with col1:
    st.subheader("Параметры запроса")
    st.json(trace["params"], expanded=False)
with col2:
    st.subheader("Токены и стоимость")
    usage = trace.get("usage") or {}
    if usage:
        estimated = " (оценка)" if usage.get("estimated") else ""
        cost = usage.get("cost_usd")
        cost_text = "нет в таблице цен" if cost is None else f"${cost:.6f}"
        st.markdown(f"- промпт: **{usage.get('prompt_tokens', '-')}**{estimated}\n"
                    f"- ответ: **{usage.get('completion_tokens', '-')}**{estimated}\n"
                    f"- модель: {usage.get('provider') or '-'} / {usage.get('model') or '-'}\n"
                    f"- стоимость: **{cost_text}**")
    else:
        st.caption("Провайдер не вернул usage.")

# ── найденные чанки ──────────────────────────────────────────────────

st.subheader(f"Найденные чанки ({len(trace['chunks'])})")
for hit in trace["chunks"]:
    page = f", стр. {hit['page']}" if hit.get("page") else ""
    with st.expander(f"№{hit['rank']} · {hit.get('source_path') or hit['filename']}{page} · "
                     f"score {hit['score']:.4f}"):
        st.caption(f"chunk_id: {hit['chunk_id']}")
        st.text(hit["text"])

# ── финальный промпт ─────────────────────────────────────────────────

if trace["final_prompt"]:
    st.subheader("Финальный промпт (то, что реально ушло в LLM)")
    st.code(trace["final_prompt"], language="text")

if trace["answer"]:
    st.subheader("Ответ")
    st.markdown(trace["answer"])
