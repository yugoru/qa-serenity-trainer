"""🔬 Поисковая лаборатория — BM25 | Векторный | Гибрид бок о бок.

Страница поиска: один запрос, три выдачи (BM25, векторный, гибрид).
Студент своими глазами видит, чем лексический поиск отличается
от семантического и что даёт гибрид.
"""

import streamlit as st

from api_client import APIError
from components.common import chunk_card, get_client, show_error, stale_index_banner
from components.icons import page_header

page_header("lab", "Поисковая лаборатория")
st.caption(
    "Один запрос — три режима поиска рядом. Попробуйте запрос с точным термином "
    "(номер бага, имя endpoint) и запрос-перефразировку: выдачи разойдутся."
)

client = get_client()
stale_index_banner()

# ── запрос слева, параметры поиска справа (на виду, не в сайдбаре) ───

query_col, params_col = st.columns([2.4, 1.2], gap="large")

with params_col, st.container(border=True):
    st.markdown("**⚙️ Параметры поиска**")
    try:
        collections = [c["name"] for c in client.list_collections()]
    except APIError:
        collections = []
    filter_col1, filter_col2 = st.columns(2)
    with filter_col1:
        collection_choice = st.selectbox("Коллекция", ["— все —", *collections])
        collection = None if collection_choice == "— все —" else collection_choice
    with filter_col2:
        source_labels = {
            "generic": "Документы", "api": "OpenAPI", "jira": "Jira",
            "confluence": "Confluence", "code": "Код", "scan": "Сканы",
        }
        source_choice = st.selectbox(
            "Тип источника", ["— все —", *source_labels],
            format_func=lambda s: source_labels.get(s, s),
        )
        source_type = None if source_choice == "— все —" else source_choice
    top_k = st.slider("top_k (сколько чанков)", 1, 20, 5)
    threshold = st.number_input(
        "Порог score (0 = выключен)", min_value=0.0, max_value=1.0,
        value=0.0, step=0.05,
        help="Чанки со score ниже порога отбрасываются "
             "(актуален для векторного режима).",
    )
    use_mmr = st.toggle(
        "MMR — разнообразие выдачи",
        help="Maximal Marginal Relevance: следующий чанк выбирается "
             "и релевантным, и непохожим на уже выбранные. Лечит выдачу "
             "из «пяти копий одного и того же».",
    )
    if use_mmr:
        mmr_lambda = st.slider("λ MMR (1 = чистая релевантность)",
                               0.0, 1.0, 0.5, 0.05)
    else:
        mmr_lambda = 0.5
    use_reranker = st.toggle(
        "Reranker — точная дорасстановка",
        help="CrossEncoder читает запрос и каждый чанк вместе — точнее "
             "быстрого сравнения векторов, но медленнее.",
    )
    if use_reranker:
        st.caption("⏳ Первое включение скачивает модель (~0.5 ГБ) — "
                   "первый запрос может идти несколько минут, дальше быстро.")

with query_col:
    query = st.text_input(
        "Запрос", placeholder="Например: какие баги связаны с оплатой?"
    )
    if not query:
        st.info(
            "Введите запрос. Хорошие примеры для сравнения режимов "
            "(на документах Serenity):\n"
            "- `SHOP-101` — точный термин: BM25 попадает сразу, векторный "
            "может промахнуться;\n"
            "- `клиент не может расплатиться` — перефразировка: векторный "
            "найдёт документы про оплату, BM25 — почти ничего;\n"
            "- `правила возврата денег` — гибрид соберёт лучшее из обоих."
        )

if query:
    filters = {"collection": collection, "source_type": source_type}
    columns = st.columns(3)
    mode_info = [
        ("bm25", "🔤 BM25 (лексический)",
         "Ищет по точным словам. Силён в терминах: SHOP-101, /cart, СеверПэй."),
        ("vector", "🧠 Векторный (семантический)",
         "Ищет по смыслу. Найдёт «оплата не проходит» по запросу «проблема с платежом»."),
        ("hybrid", "⚡ Гибрид (RRF)",
         "Смешивает оба списка: документ, найденный обоими способами, поднимается вверх."),
    ]
    for column, (mode, title, description) in zip(columns, mode_info, strict=True):
        with column:
            st.subheader(title)
            st.caption(description)
            try:
                result = client.search(
                    query=query, mode=mode, top_k=top_k,
                    threshold=threshold or None, filters=filters,
                    use_mmr=use_mmr, mmr_lambda=mmr_lambda,
                    use_reranker=use_reranker,
                )
            except APIError as exc:
                show_error(exc)
                continue
            timings = result["timings_ms"]
            timing_text = " · ".join(f"{k}: {v:.0f} мс" for k, v in timings.items())
            st.caption(timing_text or "—")
            if not result["results"]:
                st.info("Ничего не найдено")
            for hit in result["results"]:
                chunk_card(hit)

    # ── «до/после» для MMR и реранкера ───────────────────────────────
    if use_mmr or use_reranker:
        feature = "MMR" if use_mmr else "Reranker"
        st.divider()
        st.subheader(f"Эффект «{feature}»: гибридный поиск до и после")
        before_col, after_col = st.columns(2)
        try:
            plain = client.search(query=query, mode="hybrid", top_k=top_k,
                                  filters=filters)
            fancy = client.search(query=query, mode="hybrid", top_k=top_k,
                                  filters=filters, use_mmr=use_mmr,
                                  mmr_lambda=mmr_lambda, use_reranker=use_reranker)
            with before_col:
                st.markdown("**До (обычный гибрид):**")
                for hit in plain["results"]:
                    st.markdown(f"№{hit['rank']} · {hit['filename']} — "
                                f"`{hit['text'][:80]}…`")
            with after_col:
                st.markdown(f"**После ({feature}):**")
                for hit in fancy["results"]:
                    st.markdown(f"№{hit['rank']} · {hit['filename']} — "
                                f"`{hit['text'][:80]}…`")
        except APIError as exc:
            show_error(exc)
