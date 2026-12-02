"""🔍 Трейс запроса — полная прозрачность конвейера.

Отвечает на главный вопрос отладки RAG: «почему ассистент так ответил?»
Этапы с таймингами, переписанный вопрос, найденные чанки,
финальный промпт целиком и расход токенов.
"""

import pandas as pd
import streamlit as st

from api_client import APIError
from components.common import get_client, show_error
from components.icons import page_header

page_header("trace", "Трейс запроса")

client = get_client()

default_trace = st.session_state.get("last_trace_id", "")
trace_id = st.text_input("ID трейса", value=default_trace,
                         placeholder="возьмите из чата или со страницы Статистика")

if not trace_id:
    st.info("Каждый вопрос и поиск оставляет трейс. Скопируйте его ID из 💬 Чата "
            "(строка «trace: ...») или выберите на странице 📊 Статистика.")
    st.stop()

try:
    trace = client.trace(trace_id.strip())
except APIError as exc:
    show_error(exc)
    st.stop()

kind_label = {"ask": "вопрос", "compare": "вопрос + сравнение без RAG",
              "search": "поиск"}.get(trace["kind"], trace["kind"])
st.markdown(f"**Тип:** {kind_label} · **Когда:** {trace['created_at'][:19]}")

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
    st.subheader("Токены")
    usage = trace.get("usage") or {}
    if usage:
        estimated = " (оценка)" if usage.get("estimated") else ""
        st.markdown(f"- промпт: **{usage.get('prompt_tokens', '—')}**{estimated}\n"
                    f"- ответ: **{usage.get('completion_tokens', '—')}**{estimated}")
    else:
        st.caption("Провайдер не вернул usage.")

# ── найденные чанки ──────────────────────────────────────────────────

st.subheader(f"Найденные чанки ({len(trace['chunks'])})")
for hit in trace["chunks"]:
    page = f", стр. {hit['page']}" if hit.get("page") else ""
    with st.expander(f"№{hit['rank']} · {hit['filename']}{page} · "
                     f"score {hit['score']:.4f}"):
        st.text(hit["text"])

# ── финальный промпт ─────────────────────────────────────────────────

if trace["final_prompt"]:
    st.subheader("Финальный промпт (то, что реально ушло в LLM)")
    st.code(trace["final_prompt"], language="text")

if trace["answer"]:
    st.subheader("Ответ")
    st.markdown(trace["answer"])
