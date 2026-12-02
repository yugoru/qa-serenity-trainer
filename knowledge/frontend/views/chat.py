"""💬 Чат — вопросы к документам: стриминг, источники, сравнение с ответом без RAG."""

import streamlit as st

from api_client import APIError
from components.common import get_client, show_error, stale_index_banner
from components.icons import page_header

page_header("chat", "Чат с документами")

client = get_client()
stale_index_banner()

# ── настройки диалога (сайдбар) ──────────────────────────────────────

with st.sidebar:
    st.subheader("Параметры диалога")
    use_history = st.toggle(
        "Учитывать историю диалога", value=False,
        help="Вопрос «а какие у него сроки?» будет переписан в самостоятельный "
             "с учётом предыдущих сообщений (query rewriting). "
             "Переписанный вопрос виден в трейсе.",
    )
    use_cache = st.toggle(
        "⚡ Кэш ответов", value=False,
        help="Повторный (по смыслу) вопрос отвечается мгновенно из кэша. "
             "Кэш очищается при любой переиндексации. Ответы из кэша помечаются.",
    )
    try:
        exported_dialogue = client.export_history("ui-chat")
        st.download_button(
            "⬇️ Экспорт диалога (Markdown)", exported_dialogue,
            file_name="dialog.md", use_container_width=True,
        )
    except APIError:
        pass
messages = st.session_state.setdefault("chat_messages", [])

# ── панель управления прямо над чатом (видна и при свёрнутом сайдбаре) ──

mode = st.radio(
    "Режим ответа",
    ["📚 По документам (RAG)", "🤖 Без RAG — модель напрямую", "⚖️ Сравнить оба"],
    horizontal=True,
    label_visibility="collapsed",
    help="«Без RAG» отправляет вопрос напрямую выбранной модели "
         "(OpenAI/DeepSeek/Ollama…) без поиска по документам — "
         "наглядно видно, что модель отвечает «из головы».",
)
no_rag = mode.startswith("🤖")
compare_no_rag = mode.startswith("⚖️")

scope_col, clear_col = st.columns([4, 1])
with scope_col:
    try:
        collections = [c["name"] for c in client.list_collections()]
    except APIError:
        collections = []
    collection_choice = st.selectbox(
        "Где искать", ["— по всем документам —", *collections],
        label_visibility="collapsed",
        disabled=no_rag,
        help="Чат по всем документам сразу или только по одному проекту "
             "(коллекции). В режиме «Без RAG» поиск не выполняется.",
    )
    collection = (None if collection_choice == "— по всем документам —"
                  else collection_choice)
with clear_col:
    if st.button("🧹 Очистить", use_container_width=True):
        st.session_state["chat_messages"] = []
        try:
            client.clear_history("ui-chat")
        except APIError:
            pass
        st.rerun()

# ── отрисовка истории ────────────────────────────────────────────────


def render_citations(citations: list[dict]) -> None:
    if not citations:
        return
    st.markdown("**Источники:**")
    for citation in citations:
        page = f", стр. {citation['page']}" if citation.get("page") else ""
        heading = f" · {citation['heading_path']}" if citation.get("heading_path") else ""
        with st.expander(f"[{citation['number']}] {citation['filename']}{page}{heading}"):
            st.caption(f"score: {citation['score']:.4f}")
            st.text(citation["text"])


def render_found_chunks(trace_id: str | None) -> None:
    """Кнопка «Показать найденные куски» — все чанки retrieval, не только процитированные."""
    if not trace_id:
        return
    with st.expander("🔎 Показать найденные куски"):
        try:
            trace = client.trace(trace_id)
        except APIError as exc:
            show_error(exc)
            return
        if not trace["chunks"]:
            st.caption("Поиск не нашёл ни одного чанка.")
        for hit in trace["chunks"]:
            page = f", стр. {hit['page']}" if hit.get("page") else ""
            st.markdown(f"**№{hit['rank']} · {hit['filename']}{page}** — "
                        f"score `{hit['score']:.4f}`")
            st.text(hit["text"][:600] + ("…" if len(hit["text"]) > 600 else ""))
            st.divider()
        st.page_link("views/trace.py", label="Открыть полный трейс →")


for message in messages:
    with st.chat_message(message["role"]):
        if message.get("answer_no_rag") is not None:
            rag_col, plain_col = st.columns(2)
            with rag_col:
                st.markdown("**🟢 С RAG (по документам):**")
                st.markdown(message["content"])
            with plain_col:
                st.markdown("**⚪ Без RAG (модель «из головы»):**")
                st.markdown(message["answer_no_rag"])
        else:
            st.markdown(message["content"])
        if message["role"] == "assistant":
            if message.get("was_no_rag"):
                st.caption("🤖 Ответ модели БЕЗ документов (RAG выключен)")
            else:
                render_citations(message.get("citations", []))
                render_found_chunks(message.get("trace_id"))
            if message.get("trace_id"):
                st.caption(f"trace: `{message['trace_id']}`")

if not messages:
    st.info("Задайте вопрос по загруженным документам — например, возьмите готовый "
            "со страницы **📋 Промпты**. Ответ придёт со ссылками на источники [1], [2].")

# ── ввод вопроса ─────────────────────────────────────────────────────

draft = st.session_state.pop("draft_question", None)
question = st.chat_input("Ваш вопрос к документам...")
if draft and not question:
    question = draft

if question:
    messages.append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.markdown(question)

    with st.chat_message("assistant"):
        answer_placeholder = st.empty()
        answer_text = ""
        citations: list[dict] = []
        answer_no_rag = None
        trace_id = None
        from_cache = False
        was_no_rag = False
        error_shown = False
        try:
            for event in client.ask_stream(
                question=question,
                session_id="ui-chat",
                use_history=use_history,
                collection=collection,
                compare_no_rag=compare_no_rag,
                use_cache=use_cache,
                no_rag=no_rag,
            ):
                if event["type"] == "token":
                    answer_text += event["text"]
                    answer_placeholder.markdown(answer_text + "▌")
                elif event["type"] == "citations":
                    citations = event["citations"]
                elif event["type"] == "answer_no_rag":
                    answer_no_rag = event["text"]
                elif event["type"] == "done":
                    trace_id = event["trace_id"]
                    from_cache = event.get("cached", False)
                    was_no_rag = event.get("no_rag", False)
                elif event["type"] == "error":
                    show_error(APIError(event["error"], event.get("hint", "")))
                    error_shown = True
        except APIError as exc:
            show_error(exc)
            error_shown = True

        if not error_shown:
            if answer_no_rag is not None:
                answer_placeholder.empty()
                rag_col, plain_col = st.columns(2)
                with rag_col:
                    st.markdown("**🟢 С RAG (по документам):**")
                    st.markdown(answer_text)
                with plain_col:
                    st.markdown("**⚪ Без RAG (модель «из головы»):**")
                    st.markdown(answer_no_rag)
            else:
                answer_placeholder.markdown(answer_text)
            if from_cache:
                st.caption("⚡ Ответ из семантического кэша (мгновенно, без LLM). "
                           "Выключите кэш в сайдбаре, чтобы пересчитать заново.")
            if was_no_rag:
                st.caption("🤖 Ответ модели БЕЗ документов (RAG выключен) — "
                           "проверить нечем: источников нет.")
                render_citations(citations)
            else:
                render_citations(citations)
                render_found_chunks(trace_id)

            messages.append(
                {
                    "role": "assistant",
                    "content": answer_text,
                    "citations": citations,
                    "trace_id": trace_id,
                    "answer_no_rag": answer_no_rag,
                    "was_no_rag": was_no_rag,
                }
            )
            if trace_id:
                st.session_state["last_trace_id"] = trace_id
