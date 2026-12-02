"""🔎 Анализ документации — ревью коллекции фичи перед написанием тестов.

Рабочий процесс тестировщика: на тест дают документацию фичи → сначала
проверяем САМУ документацию (непротиворечивость, полнота, однозначность,
тестируемость), и только потом пишем тест-кейсы.

Как пользоваться:
1. Создайте коллекцию фичи на странице «Документы» и загрузите в неё
   все доки фичи (требования, страницы вики, задачи, спеки API).
2. Проиндексируйте.
3. Здесь: выберите коллекцию и критерии → получите отчёт ревью
   со ссылками [n] на конкретные фрагменты.
4. Дальше — страница «Тест-кейсы»: кейсы по той же коллекции.

В отличие от чата, анализ читает ВСЮ коллекцию целиком (а не топ-k
поиска) — противоречия между документами иначе не найти.
"""

import streamlit as st

from api_client import APIError
from components.common import get_client, show_error, stale_index_banner
from components.icons import page_header

page_header("audit", "Анализ документации",
            "Ревью документации фичи перед написанием тестов — с находками и ссылками")

client = get_client()
stale_index_banner()

# ── выбор коллекции и критериев ──────────────────────────────────────

try:
    collections = client.list_collections()
except APIError as exc:
    show_error(exc)
    st.stop()

named = [c for c in collections if c["documents"] > 0]
if not named:
    st.info(
        "Пока нет коллекций с документами. Рабочий процесс:\n\n"
        "1. **📂 Документы** → создайте коллекцию под фичу (например, `оплата-v2`) "
        "и загрузите в неё документацию фичи;\n"
        "2. проиндексируйте;\n"
        "3. вернитесь сюда за ревью → затем **🧫 Тест-кейсы**."
    )
    st.stop()

col1, col2 = st.columns([1, 2])
with col1:
    labels = {f"{c['name']} · {c['documents']} док.": c["name"] for c in named}
    chosen = st.selectbox("Коллекция фичи", list(labels))
    collection = labels[chosen]
with col2:
    try:
        available_checks = client.analysis_checks()
    except APIError as exc:
        show_error(exc)
        st.stop()
    titles = {c["title"]: c for c in available_checks}
    selected_titles = st.multiselect(
        "Критерии ревью",
        list(titles),
        default=list(titles),
        help="\n".join(f"**{c['title']}** — {c['description']}"
                       for c in available_checks),
    )
    checks = [titles[t]["id"] for t in selected_titles]

other_collections = [c for c in named if c["name"] != collection]
include_context = st.toggle(
    "🔗 Проверять интеграцию с остальным продуктом",
    value=bool(other_collections),
    disabled=not other_collections,
    help="Коллекции — это фичи одного продукта. К документации фичи "
         "автоматически подмешиваются связанные места из остальных коллекций "
         "(по векторной близости) — иначе анализ будет «в вакууме»: фича "
         "может быть внутренне безупречной и при этом ломать продукт. "
         + ("" if other_collections
            else "Других коллекций с документами пока нет."),
)

if st.button("🔎 Проанализировать документацию", type="primary",
             disabled=not checks):
    placeholder = st.empty()
    text = ""
    citations: list[dict] = []
    trace_id = None
    error_shown = False
    try:
        for event in client.analyze_stream(collection, checks,
                                           include_product_context=include_context):
            if event["type"] == "token":
                text += event["text"]
                placeholder.markdown(text + "▌")
            elif event["type"] == "notice":
                st.warning(event["text"])
            elif event["type"] == "citations":
                citations = event["citations"]
            elif event["type"] == "done":
                trace_id = event["trace_id"]
            elif event["type"] == "error":
                show_error(APIError(event["error"], event.get("hint", "")))
                error_shown = True
    except APIError as exc:
        show_error(exc)
        error_shown = True

    if not error_shown:
        placeholder.markdown(text)
        if citations:
            st.markdown("**Фрагменты, на которые ссылается отчёт:**")
            for citation in citations:
                page = f", стр. {citation['page']}" if citation.get("page") else ""
                with st.expander(
                    f"[{citation['number']}] {citation['filename']}{page}"
                ):
                    st.text(citation["text"])
        st.download_button(
            "⬇️ Скачать отчёт (Markdown)", text,
            file_name=f"doc-review-{collection}.md",
        )
        if trace_id:
            st.session_state["last_trace_id"] = trace_id
            st.caption(f"trace: `{trace_id}`")
        st.page_link("views/cases.py",
                     label="→ Следующий шаг: сгенерировать тест-кейсы по этой фиче")
