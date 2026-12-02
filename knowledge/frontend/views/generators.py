"""Генераторы: тест-кейсы, тестовые данные, чек-листы, баг-репорты, анализ документации.

Список генераторов и поля форм берутся из generators/_registry.yml на backend;
промпт каждого генератора - markdown-файл рядом с реестром.
"""

import streamlit as st

from api_client import APIError
from components.common import get_client, show_error, stale_index_banner
from components.icons import page_header

page_header("cases", "Генераторы",
            "Промпты из реестра generators/; опционально - с контекстом из базы знаний")

client = get_client()
stale_index_banner()

try:
    generators = client.generators()
    collections = [c["name"] for c in client.list_collections()]
except APIError as exc:
    show_error(exc)
    st.stop()

if not generators:
    st.info("Реестр генераторов пуст: проверьте generators/_registry.yml.")
    st.stop()

titles = {g["id"]: g["title"] for g in generators}
gen_id = st.selectbox("Генератор", list(titles), format_func=lambda k: titles[k])
gen = next(g for g in generators if g["id"] == gen_id)
if gen.get("description"):
    st.caption(gen["description"])

values: dict = {}
with st.form(f"gen-{gen_id}"):
    for field in gen["inputs"]:
        name = field["name"]
        label = field.get("label", name) + (" *" if field.get("required") else "")
        kind = field.get("type", "text")
        default = field.get("default", "")
        if kind == "textarea":
            values[name] = st.text_area(label, value=default, height=180)
        elif kind == "select":
            options = field.get("options") or [default]
            index = options.index(default) if default in options else 0
            values[name] = st.selectbox(label, options, index=index)
        elif kind == "collection":
            if not collections:
                st.warning("Нет коллекций: загрузите документы на странице «Документы».")
            values[name] = st.selectbox(label, collections or [""])
        elif kind == "multiselect":
            options = field.get("options") or []
            values[name] = st.multiselect(label, options, default=default or options)
        else:
            values[name] = st.text_input(label, value=default)

    use_docs = False
    collection = None
    if gen["use_docs"]:
        col1, col2 = st.columns([1, 2])
        with col1:
            use_docs = st.toggle(
                "Использовать документы продукта", value=False,
                help="Перед генерацией выполняется поиск по базе знаний (текст поля "
                     f"«{gen.get('docs_query_field') or 'первое обязательное'}»); "
                     "найденные фрагменты добавляются к промпту, ссылки [n] "
                     "превращаются в источники, всё видно в трейсе.",
            )
        with col2:
            choice = st.selectbox("Коллекция", ["- все -", *collections],
                                  disabled=not collections)
            collection = None if choice == "- все -" else choice
    submitted = st.form_submit_button("Сгенерировать", type="primary")

if submitted:
    output_box = st.empty()
    parts: list[str] = []
    citations: list[dict] = []
    usage: dict = {}
    trace_id = None
    try:
        for event in client.generate_stream(gen_id, values=values, use_docs=use_docs,
                                            collection=collection):
            kind = event["type"]
            if kind == "notice":
                st.info(event["text"])
            elif kind == "token":
                parts.append(event["text"])
                output_box.markdown("".join(parts) + " ▌")
            elif kind == "citations":
                citations = event["citations"]
            elif kind == "usage":
                usage = event
            elif kind == "done":
                trace_id = event["trace_id"]
            elif kind == "error":
                st.error(f"**{event['error']}**")
                if event.get("hint"):
                    st.info(event["hint"])
    except APIError as exc:
        show_error(exc)
    output = "".join(parts).strip()
    output_box.markdown(output)
    if citations:
        with st.expander(f"Источники ({len(citations)})"):
            for c in citations:
                st.markdown(f"**[{c['number']}] {c['filename']}**"
                            + (f" · {c['heading_path']}" if c.get("heading_path") else ""))
                st.text(c["text"][:600])
    if trace_id:
        st.session_state["last_trace_id"] = trace_id
        cost = usage.get("cost_usd")
        st.caption(
            f"trace: `{trace_id}` · токены: {usage.get('prompt_tokens', 0)}+"
            f"{usage.get('completion_tokens', 0)} · стоимость: "
            + ("-" if cost is None else f"${cost:.6f}")
        )
    if output:
        st.download_button("Скачать (Markdown)", output, file_name=f"{gen_id}.md")
