"""📂 Документы — загрузка, коллекции, индексация с живым прогрессом, удаление."""

import time

import pandas as pd
import streamlit as st

from api_client import APIError
from components.common import (
    format_bytes,
    get_client,
    show_error,
    stale_index_banner,
    status_label,
)
from components.icons import page_header

page_header("docs", "Документы")

client = get_client()
stale_index_banner()

# ── выбор коллекции ──────────────────────────────────────────────────

try:
    collections = client.list_collections()
except APIError as exc:
    show_error(exc)
    st.stop()

collection_names = [c["name"] for c in collections] or ["default"]
left, right = st.columns([3, 1])
with left:
    selected_collection = st.selectbox(
        "Коллекция (папка для документов)", ["— все —", *collection_names]
    )
with right:
    new_collection = st.text_input("Новая коллекция", placeholder="например: мой-проект")
    if st.button("Создать") and new_collection:
        try:
            client.create_collection(new_collection)
            st.rerun()
        except APIError as exc:
            show_error(exc)

active_collection = None if selected_collection == "— все —" else selected_collection

# ── загрузка ─────────────────────────────────────────────────────────

st.subheader("Загрузка")
st.caption(
    "Поддерживаются pdf, docx, pptx, xlsx, html, md, txt, csv, json, yaml, xml, "
    "изображения (png/jpg/tiff/bmp — через OCR) и zip. "
    "Загрузить папку целиком нельзя — упакуйте её в zip, это ограничение браузера."
)
upload_col, ocr_col = st.columns([3, 1])
with upload_col:
    uploaded_files = st.file_uploader(
        "Файлы или zip-архив", accept_multiple_files=True, label_visibility="collapsed"
    )
with ocr_col:
    force_ocr = st.checkbox(
        "Принудительный OCR",
        help="Распознавать текст даже там, где есть текстовый слой. "
             "Нужно для PDF с «битым» текстовым слоем.",
    )

if uploaded_files and st.button("⬆️ Загрузить", type="primary"):
    target = active_collection or "default"
    files = [(f.name, f.getvalue()) for f in uploaded_files]
    try:
        with st.spinner("Сохраняем файлы..."):
            result = client.upload_documents(files, target, force_ocr)
        if result["documents"]:
            st.success(f"Загружено файлов: {len(result['documents'])} "
                       f"в коллекцию «{target}»")
        if result["updated"]:
            st.info("Обновлены (или уже были загружены): " + ", ".join(result["updated"]))
        for error in result["errors"]:
            st.error(f"{error['filename']}: {error['error']}")
    except APIError as exc:
        show_error(exc)

# ── индексация ───────────────────────────────────────────────────────

st.subheader("Индексация")
index_col1, index_col2 = st.columns(2)
task_id = st.session_state.get("index_task_id")

with index_col1:
    if st.button("▶️ Индексировать новое и изменённое", use_container_width=True):
        try:
            st.session_state["index_task_id"] = client.start_indexing(all_docs=True)
            st.rerun()
        except APIError as exc:
            show_error(exc)
with index_col2:
    if st.button("🔁 Переиндексировать всё (force)", use_container_width=True,
                 help="Полный пересчёт чанков и эмбеддингов. Нужен после смены "
                      "chunk_size или модели эмбеддингов."):
        try:
            st.session_state["index_task_id"] = client.start_indexing(
                all_docs=True, force=True
            )
            st.rerun()
        except APIError as exc:
            show_error(exc)

if task_id:
    progress_placeholder = st.empty()
    files_placeholder = st.empty()
    while True:
        try:
            progress = client.indexing_progress(task_id)
        except APIError as exc:
            show_error(exc)
            st.session_state.pop("index_task_id", None)
            break

        with progress_placeholder.container():
            stage = progress["stage"] or "запуск"
            current = f" · {progress['current_file']}" if progress["current_file"] else ""
            st.progress(progress["percent"] / 100, text=f"{stage}{current}")
        with files_placeholder.container():
            rows = [
                {"Файл": f["filename"], "Статус": status_label(f["status"]),
                 "Ошибка": f["error"] or "",
                 "⚠️": "; ".join(f.get("warnings") or [])}
                for f in progress["files"]
            ]
            st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

        if progress["status"] in ("done", "error"):
            st.session_state.pop("index_task_id", None)
            if progress["status"] == "done":
                errors = [f for f in progress["files"] if f["status"] == "error"]
                if errors:
                    st.warning(f"Готово, но с ошибками в {len(errors)} файлах — "
                               "подробности в таблице выше.")
                else:
                    st.success("Индексация завершена ✅")
            else:
                st.error(f"Индексация прервана: {progress['error']}")
            break
        time.sleep(0.7)

# ── список документов ────────────────────────────────────────────────

st.subheader("Документы")
try:
    documents = client.list_documents(active_collection)
except APIError as exc:
    show_error(exc)
    st.stop()

if not documents:
    st.info("Пока пусто. Загрузите файлы выше — например, поэму из `examples/poem/` "
            "или документы магазина из `examples/shop/`.")
else:
    table = pd.DataFrame(
        [
            {
                "Файл": d["filename"],
                "Тип": d["source_type"],
                "Коллекция": d["collection"],
                "Статус": status_label(d["status"]),
                "OCR": "👁" if d["ocr_used"] else "",
                "Чанков": d["chunk_count"],
                "Размер": format_bytes(d["size_bytes"]),
                "Ошибка": d["error"] or "",
            }
            for d in documents
        ]
    )
    st.dataframe(table, use_container_width=True, hide_index=True)

    st.markdown("**Удаление документа**")
    doc_options = {f"{d['filename']} ({d['collection']})": d["id"] for d in documents}
    doc_to_delete = st.selectbox("Выберите документ", list(doc_options), index=None,
                                 placeholder="— документ —", label_visibility="collapsed")
    if doc_to_delete and st.button("🗑 Удалить документ и его чанки/вектора"):
        try:
            client.delete_document(doc_options[doc_to_delete])
            st.success("Удалено")
            st.rerun()
        except APIError as exc:
            show_error(exc)
