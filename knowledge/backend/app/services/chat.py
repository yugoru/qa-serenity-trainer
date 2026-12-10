"""ChatService — конвейер вопрос → ответ.

Полный путь запроса (каждый шаг виден в трейсе):

1. Переписывание вопроса (если включена история): «а сколько она стоит?»
   превращается в самостоятельный вопрос «сколько стоит ускоренная доставка?».
2. Retrieval: поиск релевантных чанков текущими настройками.
3. Сборка контекста: нумерованные фрагменты [1]…[n] в пределах бюджета.
4. Системный промпт (редактируемый) + вопрос → LLM, ответ стримится.
5. Citations: ссылки [n] из ответа связываются с конкретными чанками.
6. Опционально — параллельный ответ БЕЗ контекста («Сравнить без RAG»):
   видно, что даёт RAG по сравнению
   с голой моделью.

Метод ask() — асинхронный генератор событий. События (для SSE):
    {"type": "token", "text": ...}        — кусочек ответа
    {"type": "answer_no_rag", "text":...} — ответ без RAG (если запрошен)
    {"type": "citations", "citations": [...]}
    {"type": "usage", ...}
    {"type": "done", "trace_id": ..., "answer": ...}
    {"type": "error", "error": ..., "hint": ...}
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import uuid
from collections.abc import AsyncIterator
from typing import Any

from loguru import logger

from backend.app.core.constants import QUERY_REWRITE_PROMPT
from backend.app.core.errors import AppError
from backend.app.services.history import HistoryService
from backend.app.services.search import SearchService
from backend.app.services.trace import TraceService

# Системный промпт для ответа без RAG (режим сравнения)
NO_RAG_SYSTEM_PROMPT = (
    "Ты — ассистент. Ответь на вопрос пользователя своими знаниями, кратко."
)

# Бюджеты контекста для анализа документации. Коллекции — это фичи ОДНОГО
# продукта, поэтому анализ читает два слоя: ВСЮ коллекцию фичи + связанные
# места из остальных коллекций (иначе получится «анализ в вакууме»).
ANALYSIS_FEATURE_BUDGET = 18000   # вся документация фичи
ANALYSIS_CONTEXT_BUDGET = 6000    # связанный контекст остального продукта
ANALYSIS_CONTEXT_TOP_K = 12       # сколько фрагментов продукта максимум брать

# Критерии анализа требований: ключ → (название, что проверять)
ANALYSIS_CHECKS: dict[str, tuple[str, str]] = {
    "contradictions": (
        "Непротиворечивость",
        "найди утверждения, которые противоречат друг другу (в одном документе "
        "или между документами); для каждого конфликта укажи обе стороны",
    ),
    "completeness": (
        "Полнота",
        "найди пробелы: упомянутые, но не описанные сценарии, недостающие "
        "ограничения, вопросы без ответа (что произойдёт, если...)",
    ),
    "ambiguity": (
        "Однозначность",
        "найди расплывчатые формулировки («быстро», «удобно», «корректно», "
        "«и т.д.»), которые каждый прочитает по-своему",
    ),
    "testability": (
        "Тестируемость",
        "найди требования без измеримого критерия приёмки: как понять, что "
        "требование выполнено? предложи, чем его дополнить",
    ),
    "consistency": (
        "Согласованность терминологии",
        "найди случаи, когда одна сущность называется по-разному или один "
        "термин используется в разных значениях",
    ),
    "integration": (
        "Интеграция с продуктом",
        "проверь стыковку фичи с остальным продуктом (фрагменты из раздела "
        "«Связанный контекст»): противоречия с существующими требованиями "
        "и поведением, затронутые смежные места, расхождения терминов; "
        "каждую находку подтверждай ссылками И на фрагмент фичи, "
        "И на фрагмент продукта",
    ),
}

ANALYSIS_SYSTEM_PROMPT = """\
Ты — опытный QA-аналитик. Тебе дают пронумерованные фрагменты [1]…[n]:
сначала — документация анализируемой ФИЧИ, затем (если есть) — «Связанный
контекст остального продукта»: места продукта, которые могут пересекаться
с фичей. Проведи ревью документации фичи по указанным критериям,
учитывая, как фича встраивается в существующий продукт.

Правила:
1. Опирайся ТОЛЬКО на приведённые фрагменты; ничего не выдумывай.
2. Каждую находку подтверждай ссылками на фрагменты: [n] (для противоречий —
   ссылки на ОБЕ стороны конфликта).
3. Для каждой находки укажи серьёзность (высокая/средняя/низкая)
   и рекомендацию, как исправить.
4. Структурируй отчёт по критериям (## заголовки). Если по критерию проблем
   не найдено — так и напиши: «Проблем не найдено».
5. В конце добавь раздел «## Итог» — 2–3 предложения: готова ли документация
   к написанию тест-кейсов и что исправить в первую очередь.
6. Отвечай на русском языке.
"""


def llm_params(config) -> dict[str, Any]:
    """Параметры генерации для трейса и настроек eval-прогона.

    Без них нельзя объяснить, почему один и тот же вопрос дал разные ответы:
    температура, модель и текст системного промпта (по хешу) должны быть видны.
    """
    prompt_hash = hashlib.sha256(config.chat.system_prompt.encode("utf-8")).hexdigest()[:12]
    return {
        "llm_provider": config.llm.provider,
        "llm_model": config.llm.model,
        "temperature": config.llm.temperature,
        "max_tokens": config.llm.max_tokens,
        "prompt_hash": prompt_hash,
    }


class ChatService:
    def __init__(
        self,
        search: SearchService,
        trace_service: TraceService,
        history: HistoryService,
        get_llm,       # () -> LLMService | FakeLLM
        get_config,    # () -> AppConfig
        cache=None,        # SemanticCache | None
        get_embedder=None,  # () -> Embedder (нужен только для кэша)
    ):
        self.search = search
        self.traces = trace_service
        self.history = history
        self.get_llm = get_llm
        self.get_config = get_config
        self.cache = cache
        self.get_embedder = get_embedder

    async def ask(
        self,
        question: str,
        session_id: str = "default",
        use_history: bool = False,
        collection: str | None = None,
        compare_no_rag: bool = False,
        overrides: dict[str, Any] | None = None,
        use_cache: bool | None = None,
        no_rag: bool = False,
    ) -> AsyncIterator[dict[str, Any]]:
        """Асинхронный генератор событий ответа (см. докстринг модуля)."""
        config = self.get_config()
        llm = self.get_llm()

        # ── Режим «без RAG»: вопрос уходит модели напрямую, без поиска ──
        # Режим сравнения: показывает, что модель отвечает
        # «из головы» — сравните с ответом по документам
        if no_rag:
            async for event in self._answer_without_rag(
                llm, question, session_id, use_history, config
            ):
                yield event
            return
        retrieval = self._retrieval_params(config, overrides or {})

        # ── 0. Семантический кэш: не отвечали ли мы уже на этот вопрос? ──
        cache_enabled = (
            use_cache if use_cache is not None else config.chat.use_semantic_cache
        )
        # Для режима сравнения кэш не используется: там важен свежий прогон
        cache_enabled = cache_enabled and not compare_no_rag \
            and self.cache is not None and self.get_embedder is not None

        question_embedding: list[float] | None = None
        if cache_enabled:
            embedder = self.get_embedder()
            question_embedding = embedder.embed_texts([question], kind="query")[0]
            hit = self.cache.lookup(
                question_embedding, embedder.model_name, config.chat.cache_threshold
            )
            if hit is not None:
                async for event in self._answer_from_cache(
                    question, hit, session_id
                ):
                    yield event
                return
        trace = self.traces.create(
            kind="compare" if compare_no_rag else "ask",
            question=question,
            params={**retrieval, "collection": collection, "use_history": use_history,
                    **llm_params(config)},
            session_id=session_id,
        )

        try:
            # ── 1. Переписывание вопроса с учётом истории ────────────
            # search_query в overrides позволяет искать не по всему тексту
            # вопроса, а по короткой теме — так работает генератор
            # тест-кейсов: инструкция о формате не засоряет retrieval
            search_query = (overrides or {}).get("search_query") or question
            dialogue = (
                self.history.recent_dialogue(session_id, config.chat.history_max_messages)
                if use_history else []
            )
            if use_history and dialogue:
                trace.start_stage("Переписывание вопроса")
                search_query = await self._rewrite_question(llm, dialogue, question)
                trace.rewritten_query = search_query
                trace.end_stage(rewritten=search_query)

            # ── 2. Retrieval ─────────────────────────────────────────
            trace.start_stage("Поиск фрагментов")
            hits, search_timings = self.search.search(
                query=search_query,
                collection=collection,
                **retrieval,
            )
            trace.end_stage(found=len(hits), timings_ms=search_timings)
            trace.chunks = hits

            # ── 3. Сборка контекста ──────────────────────────────────
            trace.start_stage("Сборка контекста")
            context, used_hits = build_context(hits, config.chat.context_budget_chars)
            messages = self._build_messages(
                config.chat.system_prompt, dialogue, context, question
            )
            trace.final_prompt = format_prompt_for_trace(messages)
            trace.end_stage(fragments_used=len(used_hits),
                            context_chars=len(context))

            # ── 4. Параллельный ответ без RAG (если попросили) ───────
            no_rag_task = None
            if compare_no_rag:
                no_rag_messages = [
                    {"role": "system", "content": NO_RAG_SYSTEM_PROMPT},
                    {"role": "user", "content": question},
                ]
                no_rag_task = asyncio.create_task(llm.generate(no_rag_messages))

            # ── 5. Стриминг основного ответа ─────────────────────────
            trace.start_stage("Генерация ответа")
            answer_parts: list[str] = []
            usage: dict[str, Any] = {}
            async for event_type, payload in llm.generate_stream(messages):
                if event_type == "token":
                    answer_parts.append(payload)
                    yield {"type": "token", "text": payload}
                elif event_type == "usage":
                    usage = payload
            answer = "".join(answer_parts).strip()
            trace.end_stage(answer_chars=len(answer))
            trace.answer = answer
            usage = self.traces.annotate_usage(usage)
            trace.usage = usage

            # ── 6. Citations: [n] из ответа → чанки ──────────────────
            citations = extract_citations(answer, used_hits)
            yield {"type": "citations", "citations": citations}

            if no_rag_task is not None:
                trace.start_stage("Ответ без RAG")
                no_rag_answer, _ = await no_rag_task
                trace.end_stage(answer_chars=len(no_rag_answer))
                yield {"type": "answer_no_rag", "text": no_rag_answer}

            yield {"type": "usage", **usage}

            # ── 7. Сохранение ────────────────────────────────────────
            self.history.add_exchange(session_id, question, answer, citations, trace.id)
            trace_id = self.traces.save(trace)

            # Пополняем семантический кэш (вектор вопроса уже посчитан)
            if cache_enabled and question_embedding is not None and answer:
                self.cache.store(
                    question=question,
                    question_embedding=question_embedding,
                    embedding_model=self.get_embedder().model_name,
                    answer=answer,
                    citations=citations,
                    trace_id=trace_id,
                )

            yield {"type": "done", "trace_id": trace_id, "answer": answer,
                   "cached": False}

        except AppError as exc:
            self.traces.save(trace)  # даже неудачный запрос оставляет след
            yield {"type": "error", "error": exc.message, "hint": exc.hint}
        except Exception:
            error_id = uuid.uuid4().hex[:8]
            logger.exception("Ошибка в конвейере чата [{}]", error_id)
            self.traces.save(trace)
            yield {
                "type": "error",
                "error": f"Внутренняя ошибка (id: {error_id}).",
                "hint": "Подробности — в логах backend по этому id.",
            }

    async def analyze_collection(
        self, collection: str, checks: list[str],
        include_product_context: bool = True,
    ) -> AsyncIterator[dict[str, Any]]:
        """Ревью документации: вся коллекция фичи + связанный контекст продукта.

        Коллекции — это фичи одного продукта, поэтому анализ двухслойный:
        1) ВСЕ чанки коллекции фичи (противоречия и пробелы нельзя найти
           по топ-k выдачи);
        2) связанные фрагменты из ОСТАЛЬНЫХ коллекций — по векторной
           близости к документам фичи. Без них получится анализ в вакууме:
           фича может внутренне быть безупречной и при этом ломать продукт.
        События те же, что у ask() (token/citations/…), плюс notice.
        """
        llm = self.get_llm()
        selected = [key for key in checks if key in ANALYSIS_CHECKS] or list(ANALYSIS_CHECKS)
        trace = self.traces.create(
            kind="analysis",
            question=f"Анализ документации коллекции «{collection}»",
            params={"collection": collection, "checks": selected,
                    "include_product_context": include_product_context},
        )
        try:
            # ── 1. Вся коллекция фичи ────────────────────────────────
            trace.start_stage("Сборка документации фичи")
            rows = self.search.db.all_chunks(collection=collection)
            if not rows:
                yield {
                    "type": "error",
                    "error": f"В коллекции «{collection}» нет проиндексированных чанков.",
                    "hint": "Загрузите документы фичи в эту коллекцию на странице "
                            "«Документы» и запустите индексацию.",
                }
                return
            feature_hits = [self._row_to_hit(row, index) for index, row in enumerate(rows)]
            feature_context, used_feature = build_context(
                feature_hits, ANALYSIS_FEATURE_BUDGET
            )
            truncated = len(feature_hits) - len(used_feature)
            if truncated:
                yield {
                    "type": "notice",
                    "text": f"Коллекция большая: в анализ вошло {len(used_feature)} "
                            f"фрагментов из {len(feature_hits)} (бюджет контекста). "
                            "Для полного анализа разбейте фичу на коллекции поменьше.",
                }
            trace.end_stage(chunks_total=len(feature_hits),
                            chunks_used=len(used_feature))

            # ── 2. Связанный контекст остального продукта ────────────
            used_product: list[dict[str, Any]] = []
            product_context = ""
            if include_product_context:
                trace.start_stage("Поиск связанного контекста продукта")
                product_hits = self._related_product_chunks(collection, rows)
                if product_hits:
                    product_context, used_product = build_context(
                        product_hits, ANALYSIS_CONTEXT_BUDGET,
                        start_number=len(used_feature) + 1,
                    )
                    files = sorted({h["filename"] for h in used_product})
                    yield {
                        "type": "notice",
                        "text": f"🔗 К анализу подключён контекст остального "
                                f"продукта: {len(used_product)} фрагментов из "
                                f"{', '.join(files[:5])}"
                                + ("…" if len(files) > 5 else ""),
                    }
                trace.end_stage(product_chunks=len(used_product))
            used_hits = used_feature + used_product
            trace.chunks = used_hits

            # ── 3. Задание по выбранным критериям ────────────────────
            criteria_text = "\n".join(
                f"- **{ANALYSIS_CHECKS[key][0]}**: {ANALYSIS_CHECKS[key][1]}"
                for key in selected
            )
            user_content = f"Документация фичи «{collection}»:\n\n{feature_context}"
            if product_context:
                user_content += (
                    "\n\nСвязанный контекст остального продукта "
                    "(смежные места, на которые может влиять фича):\n\n"
                    + product_context
                )
            user_content += f"\n\nПроведи ревью по критериям:\n{criteria_text}"
            messages = [
                {"role": "system", "content": ANALYSIS_SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ]
            trace.final_prompt = format_prompt_for_trace(messages)

            # ── 3. Стриминг отчёта ───────────────────────────────────
            trace.start_stage("Генерация отчёта")
            answer_parts: list[str] = []
            usage: dict[str, Any] = {}
            async for event_type, payload in llm.generate_stream(messages):
                if event_type == "token":
                    answer_parts.append(payload)
                    yield {"type": "token", "text": payload}
                elif event_type == "usage":
                    usage = payload
            answer = "".join(answer_parts).strip()
            trace.end_stage(answer_chars=len(answer))
            trace.answer = answer
            usage = self.traces.annotate_usage(usage)
            trace.usage = usage

            citations = extract_citations(answer, used_hits)
            yield {"type": "citations", "citations": citations}
            yield {"type": "usage", **usage}
            trace_id = self.traces.save(trace)
            yield {"type": "done", "trace_id": trace_id, "answer": answer,
                   "cached": False}
        except AppError as exc:
            self.traces.save(trace)
            yield {"type": "error", "error": exc.message, "hint": exc.hint}
        except Exception:
            error_id = uuid.uuid4().hex[:8]
            logger.exception("Ошибка анализа документации [{}]", error_id)
            self.traces.save(trace)
            yield {
                "type": "error",
                "error": f"Внутренняя ошибка (id: {error_id}).",
                "hint": "Подробности — в логах backend по этому id.",
            }

    @staticmethod
    def _row_to_hit(row: dict[str, Any], index: int) -> dict[str, Any]:
        """Строка chunks из SQLite → карточка-хит (как в поиске)."""
        return {
            "chunk_id": row["id"], "doc_id": row["doc_id"],
            "filename": row["filename"], "source_path": row["filename"],
            "collection": row["collection"],
            "source_type": row["doc_source_type"], "page": row["page"],
            "heading_path": row["heading_path"], "issue_key": row["issue_key"],
            "path": row["path"], "text": row["text"],
            "score": 0.0, "rank": index + 1, "pre_rerank_rank": None,
        }

    def _related_product_chunks(
        self, feature_collection: str, feature_rows: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Найти в остальных коллекциях места, связанные с фичей.

        Запросов к LLM нет: для каждого документа фичи берём центр его
        векторов (они уже посчитаны при индексации) и ищем ближайшие чанки
        продукта за пределами коллекции фичи. Так «оплата-v2» сама притянет
        существующие требования об оплате, смежные баги и endpoint'ы.
        """
        embedder = self.get_embedder() if self.get_embedder else None
        if embedder is None:
            return []
        vectors = self.search.vector_store.get_embeddings(
            [row["id"] for row in feature_rows]
        )
        if not vectors:
            return []  # фича ещё не проиндексирована — контекст не построить

        # Центр векторов по каждому документу фичи — отдельный «зонд»:
        # многотемная фича даёт несколько зондов вместо одного размытого
        probes: dict[str, list[list[float]]] = {}
        for row in feature_rows:
            if row["id"] in vectors:
                probes.setdefault(row["doc_id"], []).append(vectors[row["id"]])

        where = {"collection": {"$ne": feature_collection}}
        best_scores: dict[str, float] = {}
        for doc_vectors in probes.values():
            dim = len(doc_vectors[0])
            centroid = [
                sum(vector[i] for vector in doc_vectors) / len(doc_vectors)
                for i in range(dim)
            ]
            for chunk_id, score in self.search.vector_store.query(
                embedder.model_name, centroid, top_k=5, where=where
            ):
                parent = chunk_id.split("::")[0]  # вопросы doc2query → чанк
                best_scores[parent] = max(best_scores.get(parent, 0.0), score)

        top = sorted(best_scores.items(), key=lambda pair: pair[1], reverse=True)
        return self.search.hydrate(top[:ANALYSIS_CONTEXT_TOP_K])

    async def _answer_without_rag(
        self, llm, question: str, session_id: str, use_history: bool, config
    ) -> AsyncIterator[dict[str, Any]]:
        """Чистый вызов модели: без retrieval, без документов, без citations."""
        trace = self.traces.create(
            kind="ask", question=question,
            params={"no_rag": True}, session_id=session_id,
        )
        try:
            messages = [{"role": "system", "content": NO_RAG_SYSTEM_PROMPT}]
            if use_history:
                messages.extend(self.history.recent_dialogue(
                    session_id, config.chat.history_max_messages
                ))
            messages.append({"role": "user", "content": question})
            trace.final_prompt = format_prompt_for_trace(messages)

            trace.start_stage("Ответ модели напрямую (без RAG)")
            answer_parts: list[str] = []
            usage: dict[str, Any] = {}
            async for event_type, payload in llm.generate_stream(messages):
                if event_type == "token":
                    answer_parts.append(payload)
                    yield {"type": "token", "text": payload}
                elif event_type == "usage":
                    usage = payload
            answer = "".join(answer_parts).strip()
            trace.end_stage(answer_chars=len(answer))
            trace.answer = answer
            usage = self.traces.annotate_usage(usage)
            trace.usage = usage

            yield {"type": "citations", "citations": []}
            yield {"type": "usage", **usage}
            self.history.add_exchange(session_id, question, answer, [], trace.id)
            trace_id = self.traces.save(trace)
            yield {"type": "done", "trace_id": trace_id, "answer": answer,
                   "cached": False, "no_rag": True}
        except AppError as exc:
            self.traces.save(trace)
            yield {"type": "error", "error": exc.message, "hint": exc.hint}
        except Exception:
            error_id = uuid.uuid4().hex[:8]
            logger.exception("Ошибка ответа без RAG [{}]", error_id)
            self.traces.save(trace)
            yield {"type": "error",
                   "error": f"Внутренняя ошибка (id: {error_id}).",
                   "hint": "Подробности — в логах backend по этому id."}

    async def _answer_from_cache(
        self, question: str, hit: dict[str, Any], session_id: str
    ) -> AsyncIterator[dict[str, Any]]:
        """Отдать сохранённый ответ мгновенно (с прозрачным трейсом)."""
        trace = self.traces.create(
            kind="ask", question=question,
            params={"cached": True, "similarity": hit["similarity"],
                    "cached_question": hit["cached_question"]},
            session_id=session_id,
        )
        trace.start_stage("Семантический кэш")
        trace.answer = hit["answer"]
        trace.end_stage(similarity=hit["similarity"],
                        cached_question=hit["cached_question"],
                        original_trace=hit["trace_id"])
        yield {"type": "token", "text": hit["answer"]}
        yield {"type": "citations", "citations": hit["citations"]}
        yield {"type": "usage", "prompt_tokens": 0, "completion_tokens": 0,
               "estimated": False}
        self.history.add_exchange(
            session_id, question, hit["answer"], hit["citations"], trace.id
        )
        trace_id = self.traces.save(trace)
        yield {"type": "done", "trace_id": trace_id, "answer": hit["answer"],
               "cached": True}

    # ── шаги ─────────────────────────────────────────────────────────

    @staticmethod
    def _retrieval_params(config, overrides: dict[str, Any]) -> dict[str, Any]:
        """Параметры поиска: настройки по умолчанию + точечные переопределения."""
        retrieval = config.retrieval
        params = {
            "mode": retrieval.mode,
            "top_k": retrieval.top_k,
            "threshold": retrieval.score_threshold,
            "use_mmr": retrieval.use_mmr,
            "mmr_lambda": retrieval.mmr_lambda,
            "use_reranker": retrieval.use_reranker,
        }
        allowed = set(params)  # search_query обрабатывается отдельно в ask()
        params.update({k: v for k, v in overrides.items() if k in allowed})
        return params

    async def _rewrite_question(
        self, llm, dialogue: list[dict[str, str]], question: str
    ) -> str:
        history_text = "\n".join(
            f"{'Пользователь' if m['role'] == 'user' else 'Ассистент'}: {m['content']}"
            for m in dialogue
        )
        messages = [
            {"role": "system", "content": QUERY_REWRITE_PROMPT},
            {
                "role": "user",
                "content": f"История диалога:\n{history_text}\n\nНовый вопрос: {question}",
            },
        ]
        rewritten, _ = await llm.generate(messages)
        rewritten = rewritten.strip()
        return rewritten or question

    @staticmethod
    def _build_messages(
        system_prompt: str,
        dialogue: list[dict[str, str]],
        context: str,
        question: str,
    ) -> list[dict[str, str]]:
        messages = [{"role": "system", "content": system_prompt}]
        messages.extend(dialogue)
        user_content = (
            f"Фрагменты документов:\n\n{context}\n\nВопрос: {question}"
            if context
            else f"Фрагменты документов: (ничего не найдено)\n\nВопрос: {question}"
        )
        messages.append({"role": "user", "content": user_content})
        return messages


# ──────────────────────────────────────────────────────────────────────
# Чистые функции (их проверяют unit-тесты)
# ──────────────────────────────────────────────────────────────────────


def build_context(
    hits: list[dict[str, Any]], budget_chars: int, start_number: int = 1
) -> tuple[str, list[dict[str, Any]]]:
    """Собрать нумерованный контекст [n]… в пределах бюджета символов.

    Возвращает (текст контекста, использованные чанки) — если бюджет мал,
    часть найденных чанков в промпт не попадёт, и citations строятся
    только по вошедшим. start_number позволяет продолжить сквозную
    нумерацию во второй секции (используется в анализе документации).
    """
    parts: list[str] = []
    used: list[dict[str, Any]] = []
    total = 0
    for number, hit in enumerate(hits, start=start_number):
        source_bits = [hit["filename"]]
        if hit.get("page"):
            source_bits.append(f"стр. {hit['page']}")
        if hit.get("heading_path"):
            source_bits.append(hit["heading_path"])
        if hit.get("issue_key"):
            source_bits.append(hit["issue_key"])
        header = f"[{number}] Источник: {', '.join(source_bits)}"
        fragment = f"{header}\n{hit['text']}"
        if total + len(fragment) > budget_chars and used:
            break  # бюджет исчерпан; хотя бы один фрагмент всегда включаем
        parts.append(fragment)
        used.append(hit)
        total += len(fragment)
    return "\n\n".join(parts), used


def extract_citations(
    answer: str, used_hits: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Найти в ответе ссылки [n] и превратить их в citations."""
    # [1], а также списки [2, 4] и [1][3] - модели пишут по-разному
    numbers = sorted({
        int(n)
        for group in re.findall(r"\[(\d+(?:\s*,\s*\d+)*)\]", answer)
        for n in re.findall(r"\d+", group)
    })
    citations = []
    for number in numbers:
        if 1 <= number <= len(used_hits):
            hit = used_hits[number - 1]
            citations.append(
                {
                    "number": number,
                    "chunk_id": hit["chunk_id"],
                    "doc_id": hit["doc_id"],
                    "filename": hit["filename"],
                    "page": hit.get("page"),
                    "heading_path": hit.get("heading_path"),
                    "text": hit["text"],
                    "score": hit["score"],
                }
            )
    return citations


def format_prompt_for_trace(messages: list[dict[str, str]]) -> str:
    """Читаемое представление промпта для трейса."""
    parts = []
    for message in messages:
        parts.append(f"── {message['role']} " + "─" * 40)
        parts.append(message["content"])
    return "\n".join(parts)
