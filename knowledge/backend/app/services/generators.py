"""GeneratorService - генераторы артефактов по реестру и markdown-промптам.

Реестр - generators/_registry.yml, промпты - generators/*.md (каталог
меняется переменной GENERATORS_DIR). Файлы перечитываются при каждом
запросе: правка промпта применяется без перезапуска.

Формат промпта: секции "--- SYSTEM ---" и "--- USER ---", плейсхолдеры
{{имя_поля}} из inputs реестра, HTML-комментарии <!-- --> модели не видны.

Типы генераторов (поле type в реестре):
- prompt (по умолчанию) - промпт + значения полей формы -> LLM;
  с опцией use_docs к промпту добавляются фрагменты из базы знаний
  (поиск по тексту поля docs_query_field), ссылки [n] превращаются
  в citations, всё пишется в трейс;
- doc_analysis - ревью документации коллекции по критериям
  (ChatService.analyze_collection): вся коллекция фичи + связанный
  контекст остальных коллекций.

Все генераторы ходят в модель через общий LLM-клиент приложения
(тот же провайдер и настройки, что у ассистента).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import yaml
from loguru import logger

from backend.app.core.errors import AppError, NotFoundError
from backend.app.services.chat import (
    ANALYSIS_CHECKS,
    build_context,
    extract_citations,
    format_prompt_for_trace,
)

_PLACEHOLDER = re.compile(r"\{\{\s*([\w.-]+)\s*\}\}")
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_SYS_MARK = re.compile(r"^\s*-{2,}\s*SYSTEM\s*-{2,}\s*$", re.IGNORECASE | re.MULTILINE)
_USR_MARK = re.compile(r"^\s*-{2,}\s*USER\s*-{2,}\s*$", re.IGNORECASE | re.MULTILINE)

DOCS_BLOCK_HEADER = (
    "Фрагменты документов продукта. Опирайся на них как на источник фактов "
    "и ссылайся на номер фрагмента в квадратных скобках: [1], [2]. "
    "Если нужного факта во фрагментах нет - так и напиши: нет в документах."
)


def split_sections(text: str) -> tuple[str, str]:
    """Разделить файл промпта на (system, user) по маркерам секций."""
    text = _HTML_COMMENT.sub("", text)
    sys_m = _SYS_MARK.search(text)
    usr_m = _USR_MARK.search(text)
    if sys_m and usr_m:
        return text[sys_m.end():usr_m.start()].strip(), text[usr_m.end():].strip()
    if usr_m:
        return "", text[usr_m.end():].strip()
    if sys_m:
        return text[sys_m.end():].strip(), ""
    return "", text.strip()


def substitute(template: str, values: dict[str, Any]) -> str:
    return _PLACEHOLDER.sub(lambda m: str(values.get(m.group(1), "")), template)


class GeneratorService:
    def __init__(self, generators_dir: Path, chat, search, traces, get_llm, get_config):
        self.dir = generators_dir
        self.chat = chat
        self.search = search
        self.traces = traces
        self.get_llm = get_llm
        self.get_config = get_config

    # ── реестр ───────────────────────────────────────────────────────

    def _registry(self) -> list[dict[str, Any]]:
        path = self.dir / "_registry.yml"
        if not path.exists():
            raise AppError(
                f"Реестр генераторов не найден: {path}.",
                hint="Проверьте GENERATORS_DIR или верните generators/_registry.yml.",
                status_code=500,
            )
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise AppError(
                f"_registry.yml не читается: {exc}",
                hint="Проверьте отступы и кавычки в YAML.",
                status_code=500,
            ) from exc
        return list(data.get("generators") or [])

    def list(self) -> list[dict[str, Any]]:
        result = []
        for gen in self._registry():
            gen_type = gen.get("type", "prompt")
            inputs = list(gen.get("inputs") or [])
            if gen_type == "doc_analysis" and not inputs:
                inputs = [
                    {"name": "collection", "label": "Коллекция", "type": "collection",
                     "required": True},
                    {"name": "checks", "label": "Критерии", "type": "multiselect",
                     "options": list(ANALYSIS_CHECKS), "default": list(ANALYSIS_CHECKS)},
                ]
            result.append(
                {
                    "id": gen["id"],
                    "title": gen.get("title", gen["id"]),
                    "description": gen.get("description", ""),
                    "type": gen_type,
                    "prompt_file": gen.get("prompt_file"),
                    "temperature": gen.get("temperature"),
                    "use_docs": bool(gen.get("use_docs", gen_type == "prompt")),
                    "docs_query_field": gen.get("docs_query_field"),
                    "inputs": inputs,
                }
            )
        return result

    def get(self, gen_id: str) -> dict[str, Any]:
        for gen in self.list():
            if gen["id"] == gen_id:
                return gen
        available = ", ".join(g["id"] for g in self.list()) or "(пусто)"
        raise NotFoundError(
            f"Генератор «{gen_id}» не найден в реестре.",
            hint=f"Доступные: {available}",
        )

    @staticmethod
    def _with_defaults(gen: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
        merged = dict(values)
        for field in gen["inputs"]:
            name = field.get("name")
            if name and not str(merged.get(name, "")).strip() and "default" in field:
                merged[name] = field["default"]
        return merged

    @staticmethod
    def _missing(gen: dict[str, Any], values: dict[str, Any]) -> list[str]:
        return [
            field.get("label", field.get("name"))
            for field in gen["inputs"]
            if field.get("required") and not str(values.get(field.get("name"), "")).strip()
        ]

    def render(self, gen: dict[str, Any], values: dict[str, Any]) -> tuple[str, str]:
        """(system, user) с подставленными значениями полей."""
        path = self.dir / (gen.get("prompt_file") or "")
        if not gen.get("prompt_file") or not path.exists():
            raise AppError(
                f"Файл промпта генератора «{gen['id']}» не найден: {path}.",
                hint="Проверьте поле prompt_file в _registry.yml.",
                status_code=500,
            )
        system, user = split_sections(path.read_text(encoding="utf-8"))
        return substitute(system, values), substitute(user, values)

    # ── запуск ───────────────────────────────────────────────────────

    async def run(
        self,
        gen_id: str,
        values: dict[str, Any],
        use_docs: bool = False,
        collection: str | None = None,
        top_k: int | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Асинхронный генератор событий: notice, token, citations, usage, done, error."""
        try:
            gen = self.get(gen_id)
            values = self._with_defaults(gen, values or {})
            missing = self._missing(gen, values)
            if missing:
                raise AppError(
                    "Заполните обязательные поля: " + ", ".join(missing),
                    hint="Список полей генератора: GET /api/generators.",
                )
        except AppError as exc:
            yield {"type": "error", "error": exc.message, "hint": exc.hint}
            return

        if gen["type"] == "doc_analysis":
            checks = values.get("checks") or []
            if isinstance(checks, str):
                checks = [c.strip() for c in checks.split(",") if c.strip()]
            async for event in self.chat.analyze_collection(
                str(values.get("collection") or collection or ""), checks,
                include_product_context=str(values.get("include_product_context", "true"))
                .lower() not in ("0", "false", "no", "нет"),
            ):
                yield event
            return

        async for event in self._run_prompt(gen, values, use_docs, collection, top_k):
            yield event

    async def _run_prompt(
        self, gen: dict[str, Any], values: dict[str, Any], use_docs: bool,
        collection: str | None, top_k: int | None,
    ) -> AsyncIterator[dict[str, Any]]:
        config = self.get_config()
        trace = self.traces.create(
            kind="generate",
            question=f"Генератор «{gen['title']}»",
            params={"generator": gen["id"], "values": values,
                    "use_docs": use_docs, "collection": collection},
        )
        try:
            system, user = self.render(gen, values)
            used_hits: list[dict[str, Any]] = []
            if use_docs:
                query = self._docs_query(gen, values)
                trace.start_stage("Поиск фрагментов документов")
                hits, timings = self.search.search(
                    query=query,
                    mode=config.retrieval.mode,
                    top_k=top_k or config.retrieval.top_k,
                    collection=collection,
                    use_mmr=config.retrieval.use_mmr,
                    mmr_lambda=config.retrieval.mmr_lambda,
                    use_reranker=config.retrieval.use_reranker,
                )
                context, used_hits = build_context(hits, config.chat.context_budget_chars)
                trace.end_stage(query=query[:200], found=len(hits),
                                fragments_used=len(used_hits), timings_ms=timings)
                trace.chunks = used_hits
                if used_hits:
                    user = f"{user}\n\n{DOCS_BLOCK_HEADER}\n\n{context}"
                    files = sorted({h["filename"] for h in used_hits})
                    yield {"type": "notice",
                           "text": f"Контекст из базы знаний: {len(used_hits)} фрагментов "
                                   f"из {', '.join(files[:5])}"
                                   + ("..." if len(files) > 5 else "")}
                else:
                    yield {"type": "notice",
                           "text": "В базе знаний ничего не нашлось - генерация без документов."}

            messages = []
            if system:
                messages.append({"role": "system", "content": system})
            messages.append({"role": "user", "content": user})
            trace.final_prompt = format_prompt_for_trace(messages)

            overrides = {}
            if gen.get("temperature") is not None:
                overrides["temperature"] = float(gen["temperature"])
            trace.start_stage("Генерация")
            parts: list[str] = []
            usage: dict[str, Any] = {}
            async for event_type, payload in self.get_llm().generate_stream(
                messages, **overrides
            ):
                if event_type == "token":
                    parts.append(payload)
                    yield {"type": "token", "text": payload}
                elif event_type == "usage":
                    usage = payload
            output = "".join(parts).strip()
            trace.end_stage(answer_chars=len(output))
            trace.answer = output
            usage = self.traces.annotate_usage(usage)
            trace.usage = usage

            citations = extract_citations(output, used_hits) if used_hits else []
            yield {"type": "citations", "citations": citations}
            yield {"type": "usage", **usage}
            trace_id = self.traces.save(trace)
            yield {"type": "done", "trace_id": trace_id, "answer": output, "cached": False}
        except AppError as exc:
            self.traces.save(trace)
            yield {"type": "error", "error": exc.message, "hint": exc.hint}
        except Exception:
            error_id = uuid.uuid4().hex[:8]
            logger.exception("Ошибка генератора {} [{}]", gen["id"], error_id)
            self.traces.save(trace)
            yield {"type": "error", "error": f"Внутренняя ошибка (id: {error_id}).",
                   "hint": "Подробности - в логах backend по этому id."}

    @staticmethod
    def _docs_query(gen: dict[str, Any], values: dict[str, Any]) -> str:
        """Текст для поиска по базе знаний: поле docs_query_field или первое обязательное."""
        field = gen.get("docs_query_field")
        if not field:
            required = [f["name"] for f in gen["inputs"] if f.get("required")]
            field = required[0] if required else (gen["inputs"][0]["name"] if gen["inputs"] else "")
        return str(values.get(field, ""))[:1000]
