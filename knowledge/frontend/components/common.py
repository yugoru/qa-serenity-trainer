"""Общие элементы UI: клиент, ошибки, баннер устаревшего индекса, карточки чанков."""

from __future__ import annotations

import streamlit as st

from api_client import APIClient, APIError  # noqa: E402 — frontend/ в sys.path Streamlit


@st.cache_resource
def get_client() -> APIClient:
    """Один APIClient на всё приложение."""
    return APIClient()


def show_error(error: APIError) -> None:
    """Показать ошибку backend: что случилось + что сделать."""
    st.error(f"**{error.message}**")
    if error.hint:
        st.info(f"💡 {error.hint}")


def guard_backend() -> dict | None:
    """Проверить доступность backend. Возвращает health или None (с ошибкой на экране)."""
    try:
        return get_client().health()
    except APIError as exc:
        show_error(exc)
        return None


def stale_index_banner(health: dict | None = None) -> None:
    """Баннер «Требуется переиндексация» — показывается на всех страницах."""
    try:
        if health is None:
            health = get_client().health()
    except APIError:
        return
    index = health.get("index", {})
    if index.get("stale"):
        reason = index.get("stale_reason") or ""
        st.warning(
            f"⚠️ **Требуется переиндексация.** {reason} "
            "Откройте «Документы» и нажмите «Переиндексировать всё»."
        )


def chunk_card(hit: dict, show_score: bool = True) -> None:
    """Карточка найденного чанка: источник, score, текст."""
    source_bits = [f"**{hit['filename']}**"]
    if hit.get("page"):
        source_bits.append(f"стр. {hit['page']}")
    if hit.get("heading_path"):
        source_bits.append(hit["heading_path"])
    if hit.get("issue_key"):
        source_bits.append(f"`{hit['issue_key']}`")
    header = " · ".join(source_bits)

    score_text = f" — score `{hit['score']:.4f}`" if show_score else ""
    rerank_note = ""
    if hit.get("pre_rerank_rank") and hit["pre_rerank_rank"] != hit["rank"]:
        rerank_note = f" (до реранка: №{hit['pre_rerank_rank']})"

    with st.expander(f"№{hit['rank']}{rerank_note} · {hit['filename']}", expanded=False):
        st.markdown(header + score_text)
        st.text(hit["text"])


def format_bytes(size: int) -> str:
    value = float(size)
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if value < 1024 or unit == "ГБ":
            return f"{value:.1f} {unit}" if unit != "Б" else f"{int(value)} {unit}"
        value /= 1024
    return f"{value:.1f} ГБ"


STATUS_LABELS = {
    "uploaded": "⬜ загружен",
    "parsing": "🔄 парсинг",
    "ocr": "👁 OCR",
    "chunking": "🔄 чанкование",
    "embedding": "🔄 эмбеддинги",
    "indexing": "🔄 индексация",
    "indexed": "✅ проиндексирован",
    "error": "❌ ошибка",
    "skipped": "⏭ пропущен",
    "pending": "⬜ в очереди",
    "done": "✅ готово",
}


def status_label(status: str) -> str:
    return STATUS_LABELS.get(status, status)
