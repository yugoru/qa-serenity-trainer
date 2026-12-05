"""⚙️ Настройки — LLM, эмбеддинги, чанкование, retrieval, промпт, профили, danger zone."""

import json

import streamlit as st

from api_client import APIError
from components.common import get_client, show_error, stale_index_banner
from components.icons import page_header

page_header("settings", "Настройки")

client = get_client()
stale_index_banner()

try:
    settings = client.get_settings()
except APIError as exc:
    show_error(exc)
    st.stop()

config = settings["config"]
presets = {p["id"]: p for p in settings["llm_presets"]}


def save(partial: dict) -> None:
    try:
        client.update_settings(partial)
        st.success("Сохранено")
        st.rerun()
    except APIError as exc:
        show_error(exc)


tab_llm, tab_embed, tab_chunk, tab_retrieval, tab_prompt, tab_profiles, tab_danger = st.tabs(
    ["LLM", "Embeddings", "Chunking", "Retrieval", "Prompt", "Профили", "Danger zone"]
)

# ── LLM ──────────────────────────────────────────────────────────────

with tab_llm:
    st.markdown("**Провайдер LLM** — облачный (ключ в `.env`) или локальный (без ключа).")
    llm = config["llm"]
    group_order = {"ru": 0, "local": 1, "global": 2, "service": 3}
    provider_ids = sorted(presets, key=lambda p: group_order.get(presets[p].get("group"), 9))
    provider = st.selectbox(
        "Провайдер", provider_ids,
        index=provider_ids.index(llm["provider"]) if llm["provider"] in provider_ids else 0,
        format_func=lambda p: presets[p]["title"],
    )
    preset = presets[provider]

    info = [f"Оплата: {preset['payment']}" if preset.get("payment") else ""]
    if preset.get("free"):
        info.append(f"Бесплатно: {preset['free']}")
    if preset.get("signup"):
        info.append(f"[Где взять ключ]({preset['signup']})")
    if preset.get("docs"):
        info.append(f"[Документация]({preset['docs']})")
    st.caption(" · ".join(part for part in info if part))
    if preset.get("note"):
        st.info(preset["note"])
    if not preset.get("verified", True):
        st.warning("Адрес этого провайдера не сверен с официальной документацией. "
                   "Проверьте подключение командой `make llm-check`.")

    missing = preset.get("missing") or []
    if missing:
        st.error(
            "Не хватает настроек в `.env`: "
            + ", ".join(f"`{name}`" for name in missing)
            + ". Шаблон - `.env.example`; после правки перезапустите приложение. "
              "Проверка подключения: `make llm-check`."
        )
    elif preset["needs_key"]:
        st.success(f"Ключ найден в .env ({preset['key_env_var']})")

    model = st.text_input(
        "Модель",
        value=llm["model"] if provider == llm["provider"]
        else preset["default_model"],
    )
    if provider == llm["provider"] and st.button("📥 Показать доступные модели"):
        result = client.llm_models()
        if result.get("error"):
            show_error(APIError(result["error"], result.get("hint", "")))
        elif result["models"]:
            st.code("\n".join(result["models"]))
        else:
            st.info("Модели не найдены — скачайте ниже (для Ollama) или "
                    "загрузите модель в LM Studio.")

    # ── скачивание локальной модели прямо из настроек (только Ollama) ──
    if provider == "ollama":
        with st.expander("⬇️ Скачать локальную модель в Ollama"):
            st.warning(
                "⚠️ **Подбирайте модель под параметры компьютера.** Модель "
                "должна помещаться в оперативную память, иначе будет "
                "мучительно медленно или совсем не запустится. На CPU "
                "7B-модель отвечает десятки секунд — для занятия это "
                "нормально, для нетерпеливых есть модели поменьше."
            )
            recommended = {
                "qwen2.5:1.5b-instruct — ~1 ГБ, хватит 4 ГБ RAM (слабые машины)":
                    "qwen2.5:1.5b-instruct",
                "qwen2.5:3b-instruct — ~2 ГБ, хватит 8 ГБ RAM":
                    "qwen2.5:3b-instruct",
                "qwen2.5:7b-instruct — ~4.7 ГБ, нужно 8–16 ГБ RAM (рекомендуем: лучший русский)":
                    "qwen2.5:7b-instruct",
                "Другая (введу имя сама)": None,
            }
            choice = st.radio("Модель", list(recommended),
                              label_visibility="collapsed")
            pull_model = recommended[choice] or st.text_input(
                "Имя модели с ollama.com/library",
                placeholder="например: gemma2:9b-instruct-q4_0",
            )
            if st.button("⬇️ Скачать", disabled=not pull_model):
                progress = st.progress(0.0, text="Подключаюсь к Ollama...")
                failed = False
                try:
                    for event in client.ollama_pull_stream(pull_model):
                        if event["status"] == "error":
                            show_error(APIError(event["error"],
                                                event.get("hint", "")))
                            failed = True
                            break
                        total = event.get("total") or 0
                        completed = event.get("completed") or 0
                        fraction = completed / total if total else 0.0
                        progress.progress(
                            min(fraction, 1.0),
                            text=f"{event['status']} "
                                 f"({completed // 1024 // 1024} / "
                                 f"{total // 1024 // 1024} МБ)" if total
                            else event["status"],
                        )
                except APIError as exc:
                    show_error(exc)
                    failed = True
                if not failed:
                    progress.progress(1.0, text="Готово ✅")
                    st.success(f"Модель «{pull_model}» скачана. Впишите её имя "
                               "в поле «Модель» выше и сохраните.")

    base_url = None
    if provider == "custom":
        base_url = st.text_input(
            "Base URL (OpenAI-совместимый endpoint)",
            value=llm.get("base_url") or "",
            placeholder="https://llm-proxy.mycompany.ru/v1",
        )

    col1, col2, col3 = st.columns(3)
    with col1:
        temperature = st.slider("Temperature", 0.0, 2.0, float(llm["temperature"]), 0.1,
                                help="0 — максимально предсказуемые ответы "
                                     "(рекомендуется для RAG).")
    with col2:
        max_tokens = st.number_input("Max tokens ответа", 128, 32000,
                                     int(llm["max_tokens"]), step=128)
    with col3:
        timeout = st.number_input("Timeout, сек", 5.0, 600.0,
                                  float(llm["timeout_seconds"]), step=5.0)

    if st.button("💾 Сохранить LLM", type="primary"):
        payload = {
            "provider": provider, "model": model, "temperature": temperature,
            "max_tokens": int(max_tokens), "timeout_seconds": timeout,
        }
        if provider == "custom":
            payload["base_url"] = base_url or None
        else:
            payload["base_url"] = None
        save({"llm": payload})

# ── Embeddings ───────────────────────────────────────────────────────

with tab_embed:
    embed = config["embeddings"]
    st.markdown(
        "**Модель эмбеддингов** превращает текст в вектора. "
        "⚠️ Смена модели делает индекс несовместимым — потребуется переиндексация."
    )
    embed_provider = st.radio(
        "Провайдер", ["local", "api"],
        index=0 if embed["provider"] != "api" else 1,
        format_func=lambda p: "Локальная (sentence-transformers)"
        if p == "local" else "API (OpenAI-совместимый)",
        horizontal=True,
    )
    if embed_provider == "local":
        known_models = [
            "BAAI/bge-m3",
            "intfloat/multilingual-e5-small",
            "sentence-transformers/all-MiniLM-L6-v2",
        ]
        current = embed["model"]
        options = known_models + ([current] if current not in known_models else [])
        local_model = st.selectbox(
            "Модель", options, index=options.index(current),
            help="bge-m3 — лучшая для русского (предзагружена в Docker); "
                 "e5-small — лёгкая; MiniLM — совсем лёгкая, но слаба в русском. "
                 "Для e5-моделей префиксы query:/passage: добавляются автоматически.",
        )
        if st.button("💾 Сохранить Embeddings", type="primary"):
            save({"embeddings": {"provider": "local", "model": local_model}})
    else:
        api_base = st.text_input("Base URL", value=embed["api_base_url"])
        api_model = st.text_input("Модель", value=embed["api_model"])
        st.caption("Ключ берётся из `EMBEDDINGS_API_KEY` в `.env`.")
        if st.button("💾 Сохранить Embeddings", type="primary"):
            save({"embeddings": {"provider": "api", "api_base_url": api_base,
                                 "api_model": api_model}})

# ── Chunking ─────────────────────────────────────────────────────────

with tab_chunk:
    chunking = config["chunking"]
    st.markdown(
        "**Чанкование** — главная «крутилка» RAG. Маленькие чанки точны, но теряют "
        "контекст; большие — размывают поиск. ⚠️ Изменения требуют переиндексации."
    )
    chunk_size = st.slider("Размер чанка, символов", 100, 2000,
                           int(chunking["chunk_size"]), 50)
    chunk_overlap = st.slider("Перекрытие чанков, символов", 0, 400,
                              int(chunking["chunk_overlap"]), 10,
                              help="Хвост предыдущего чанка попадает в начало "
                                   "следующего — мысль на границе не теряется.")
    enrich = st.toggle(
        "📎 Контекстное обогащение чанков",
        value=config["chunking"].get("enrich_chunks", False),
        help="При индексации LLM дописывает к каждому чанку 1–2 предложения "
             "о том, из какого документа/раздела он и о чём, — и вектор "
             "считается по обогащённому тексту. Фрагменты перестают быть "
             "«вырванными из контекста» и находятся точнее. "
             "⚠️ Требует работающего LLM (вместе с doc2query — один общий "
             "вызов на чанк).",
    )
    doc2query = st.toggle(
        "🧠 Генерировать вопросы к чанкам (doc2query)",
        value=config["chunking"].get("generate_questions", False),
        help="При индексации LLM сочиняет 1–3 вопроса к каждому чанку, и их "
             "вектора индексируются рядом: вопрос пользователя семантически "
             "ближе к «вопросу о тексте», чем к самому тексту. "
             "⚠️ Требует работающего LLM и удорожает индексацию "
             "(один LLM-вызов на чанк).",
    )
    conflicts = st.toggle(
        "⚠️ Детектор противоречий при индексации",
        value=config["chunking"].get("detect_conflicts", False),
        help="Новые чанки сверяются с ближайшими по смыслу фрагментами других "
             "документов; подозрительные пары проверяет LLM, и конфликт "
             "(«новая редакция противоречит старому регламенту») подсвечивается "
             "прямо в результатах индексации. ⚠️ До 6 LLM-вызовов на документ.",
    )
    summaries = st.toggle(
        "🗂 Сводка коллекции (обзорный чанк)",
        value=config["chunking"].get("generate_summaries", False),
        help="После индексации LLM обновляет документ «[Сводка] <коллекция>» — "
             "широкие вопросы («о чём эта документация?») находят сводку, "
             "а не случайный фрагмент. Один LLM-вызов на коллекцию.",
    )
    if st.button("💾 Сохранить Chunking", type="primary"):
        save({"chunking": {"chunk_size": chunk_size, "chunk_overlap": chunk_overlap,
                           "generate_questions": doc2query,
                           "enrich_chunks": enrich,
                           "detect_conflicts": conflicts,
                           "generate_summaries": summaries}})

# ── Retrieval ────────────────────────────────────────────────────────

with tab_retrieval:
    retrieval = config["retrieval"]
    mode = st.selectbox(
        "Режим поиска по умолчанию", ["hybrid", "vector", "bm25"],
        index=["hybrid", "vector", "bm25"].index(retrieval["mode"]),
        format_func={"hybrid": "Гибрид (рекомендуется)",
                     "vector": "Векторный", "bm25": "BM25"}.get,
    )
    top_k = st.slider("top_k", 1, 20, int(retrieval["top_k"]))
    rrf_k = st.number_input("Константа k в RRF", 1, 500, int(retrieval["rrf_k"]),
                            help="Сглаживание вкладов позиций при слиянии списков "
                                 "гибридного поиска (обычно 60).")
    col1, col2 = st.columns(2)
    with col1:
        use_mmr = st.toggle("MMR по умолчанию", value=retrieval["use_mmr"])
        mmr_lambda = st.slider("λ MMR", 0.0, 1.0, float(retrieval["mmr_lambda"]), 0.05)
    with col2:
        use_reranker = st.toggle(
            "Reranker по умолчанию", value=retrieval["use_reranker"],
            help="По умолчанию лёгкая модель (~0.5 ГБ). Точнее, но тяжелее: "
                 "BAAI/bge-reranker-v2-m3 (~2.3 ГБ, секунды на запрос на CPU).",
        )
        reranker_model = st.text_input("Модель реранкера",
                                       value=retrieval["reranker_model"])
    if st.button("💾 Сохранить Retrieval", type="primary"):
        save({"retrieval": {
            "mode": mode, "top_k": top_k, "rrf_k": int(rrf_k),
            "use_mmr": use_mmr, "mmr_lambda": mmr_lambda,
            "use_reranker": use_reranker, "reranker_model": reranker_model,
        }})

# ── Prompt ───────────────────────────────────────────────────────────

with tab_prompt:
    st.markdown(
        "**Системный промпт** — инструкция ассистенту. Фраза честного отказа "
        "«Ответ в документах не найден» должна остаться дословно: её проверяет eval."
    )
    prompt_text = st.text_area(
        "Системный промпт", value=config["chat"]["system_prompt"], height=300
    )
    col1, col2 = st.columns(2)
    with col1:
        if st.button("💾 Сохранить промпт", type="primary"):
            save({"chat": {"system_prompt": prompt_text}})
    with col2:
        if st.button("↩️ Сбросить к дефолту"):
            save({"chat": {"system_prompt": settings["default_system_prompt"]}})
    budget = st.number_input(
        "Бюджет контекста, символов", 500, 100000,
        int(config["chat"]["context_budget_chars"]), step=500,
        help="Сколько символов найденных фрагментов максимум попадёт в промпт.",
    )
    cache_default = st.toggle(
        "⚡ Семантический кэш ответов по умолчанию",
        value=config["chat"].get("use_semantic_cache", False),
        help="Повторный по смыслу вопрос отвечается мгновенно из кэша. "
             "Кэш автоматически очищается при любой переиндексации. "
             "В чате кэш можно включать/выключать на каждый вопрос.",
    )
    if st.button("💾 Сохранить бюджет и кэш"):
        save({"chat": {"context_budget_chars": int(budget),
                       "use_semantic_cache": cache_default}})

# ── Профили ──────────────────────────────────────────────────────────

with tab_profiles:
    st.markdown("**Профиль** — все настройки одним JSON: удобно передать другу "
                "или зафиксировать удачную конфигурацию.")
    col1, col2 = st.columns(2)
    with col1:
        try:
            profile = client.export_settings()
            st.download_button(
                "⬇️ Экспорт профиля (JSON)",
                json.dumps(profile, ensure_ascii=False, indent=2),
                file_name="qa-rag-studio-profile.json",
                use_container_width=True,
            )
        except APIError as exc:
            show_error(exc)
    with col2:
        uploaded_profile = st.file_uploader("Импорт профиля", type=["json"])
        if uploaded_profile and st.button("⬆️ Импортировать", use_container_width=True):
            try:
                client.import_settings(json.loads(uploaded_profile.getvalue()))
                st.success("Профиль применён")
                st.rerun()
            except (APIError, json.JSONDecodeError) as exc:
                if isinstance(exc, APIError):
                    show_error(exc)
                else:
                    st.error(f"Файл не является корректным JSON: {exc}")

# ── Danger zone ──────────────────────────────────────────────────────

with tab_danger:
    st.markdown("### 🧨 Опасная зона")
    st.warning("Действия ниже необратимы. Подумайте дважды.")

    st.markdown("**Очистить векторный индекс** — документы и настройки остаются, "
                "вектора удаляются. Нужна переиндексация.")
    confirm_reset = st.checkbox("Да, я хочу очистить индекс")
    if st.button("🧹 Очистить индекс", disabled=not confirm_reset):
        try:
            client.reset_index()
            st.success("Индекс очищен — запустите переиндексацию на странице «Документы».")
        except APIError as exc:
            show_error(exc)

    st.divider()
    st.markdown("**Удалить всё** — документы, чанки, индексы, история, трейсы, отчёты.")
    confirm_wipe = st.text_input(
        'Для подтверждения введите слово "УДАЛИТЬ"', placeholder="УДАЛИТЬ"
    )
    if st.button("💣 Удалить все данные", disabled=confirm_wipe != "УДАЛИТЬ"):
        try:
            client.wipe_all()
            st.success("Все данные удалены. Начните с чистого листа 🙂")
        except APIError as exc:
            show_error(exc)
