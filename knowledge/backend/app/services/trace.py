"""TraceService — полная прозрачность каждого запроса.

Принцип проекта: система всегда может показать, что именно она сделала.
Трейс запроса — это запись всех этапов конвейера: переписанный вопрос,
найденные чанки, финальный промпт ЦЕЛИКОМ, тайминги и расход токенов.

Для QA-специалиста трейс — главный инструмент отладки RAG:
«почему ассистент так ответил?» всегда сводится к «что было в промпте?».
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

from loguru import logger

from backend.app.core.constants import TRACE_MAX_RECORDS
from backend.app.models.db import Database


class TraceBuilder:
    """Копилка одного запроса: этапы добавляются по ходу конвейера."""

    def __init__(self, kind: str, question: str | None = None,
                 params: dict[str, Any] | None = None, session_id: str | None = None):
        self.id = uuid.uuid4().hex
        self.kind = kind
        self.question = question
        self.params = params or {}
        self.session_id = session_id
        self.rewritten_query: str | None = None
        self.stages: list[dict[str, Any]] = []
        self.chunks: list[dict[str, Any]] = []
        self.final_prompt: str | None = None
        self.answer: str | None = None
        self.usage: dict[str, Any] = {}
        # Абсолютное время начала (для экспорта в OpenTelemetry) и точка
        # отсчёта для смещений этапов
        self.started_unix_ns = time.time_ns()
        self._t0 = time.perf_counter()
        self._stage_started: float | None = None
        self._stage_name: str | None = None

    def _offset_ms(self, moment: float) -> float:
        return round((moment - self._t0) * 1000, 2)

    def start_stage(self, name: str) -> None:
        self._stage_name = name
        self._stage_started = time.perf_counter()

    def end_stage(self, **detail: Any) -> None:
        """Закрыть текущий этап, записав длительность и детали."""
        if self._stage_started is None:
            return
        duration_ms = (time.perf_counter() - self._stage_started) * 1000
        self.stages.append(
            {"name": self._stage_name, "duration_ms": round(duration_ms, 2),
             "start_offset_ms": self._offset_ms(self._stage_started),
             "detail": detail}
        )
        self._stage_started = None
        self._stage_name = None

    def add_stage(self, name: str, duration_ms: float, **detail: Any) -> None:
        """Добавить этап с уже известной длительностью (например, из поиска)."""
        start = time.perf_counter() - duration_ms / 1000
        self.stages.append(
            {"name": name, "duration_ms": round(duration_ms, 2),
             "start_offset_ms": max(0.0, self._offset_ms(start)), "detail": detail}
        )

    @property
    def total_ms(self) -> float:
        return round((time.perf_counter() - self._t0) * 1000, 2)

    def to_row(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "question": self.question,
            "rewritten_query": self.rewritten_query,
            "params": self.params,
            "stages": self.stages,
            "chunks": self.chunks,
            "final_prompt": self.final_prompt,
            "answer": self.answer,
            "usage": self.usage,
            "session_id": self.session_id,
        }


class TraceService:
    """Сохранение и чтение трейсов.

    При сохранении usage дополняется провайдером, моделью и стоимостью
    (таблица цен config/prices.yaml), а при включённом OTEL_ENABLED трейс
    дополнительно уходит в OpenTelemetry-коллектор (services/otel.py).
    """

    def __init__(self, db: Database, get_config=None, prices=None, exporter=None):
        self.db = db
        self.get_config = get_config  # () -> AppConfig
        self.prices = prices          # PriceTable | None
        self.exporter = exporter      # OTelExporter | None

    def create(self, kind: str, question: str | None = None,
               params: dict[str, Any] | None = None,
               session_id: str | None = None) -> TraceBuilder:
        return TraceBuilder(kind, question, params, session_id)

    def annotate_usage(self, usage: dict[str, Any]) -> dict[str, Any]:
        """usage + провайдер, модель и стоимость по таблице цен."""
        if not usage or self.get_config is None or self.prices is None:
            return usage
        llm = self.get_config().llm
        return self.prices.annotate(usage, llm.provider, llm.model)

    def save(self, trace: TraceBuilder) -> str:
        trace.usage = self.annotate_usage(trace.usage)
        self.db.save_trace(trace.to_row())
        if self.exporter is not None:
            try:
                self.exporter.export(trace, self.get_config() if self.get_config else None)
            except Exception as exc:  # экспорт не должен ломать запрос
                logger.warning("OTel-экспорт трейса не удался: {}", exc)
        # Ретеншн: трейсы содержат полные промпты и куски документов,
        # бесконечно копить их не нужно
        self.db.prune_traces(TRACE_MAX_RECORDS)
        return trace.id

    def clear(self) -> None:
        """Удалить все трейсы (кнопка на странице «Статистика»)."""
        self.db.delete_all_traces()

    def get(self, trace_id: str) -> dict[str, Any] | None:
        row = self.db.get_trace(trace_id)
        if row is None:
            return None
        return self._row_to_dict(row)

    def recent(self, limit: int = 20) -> list[dict[str, Any]]:
        result = []
        for row in self.db.recent_traces(limit):
            stages = json.loads(row["stages_json"] or "[]")
            result.append(
                {
                    "id": row["id"],
                    "kind": row["kind"],
                    "question": row["question"],
                    "created_at": row["created_at"],
                    "total_ms": round(sum(s.get("duration_ms", 0) for s in stages), 1),
                }
            )
        return result

    @staticmethod
    def _row_to_dict(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": row["id"],
            "kind": row["kind"],
            "question": row["question"],
            "rewritten_query": row["rewritten_query"],
            "params": json.loads(row["params_json"] or "{}"),
            "stages": json.loads(row["stages_json"] or "[]"),
            "chunks": json.loads(row["chunks_json"] or "[]"),
            "final_prompt": row["final_prompt"],
            "answer": row["answer"],
            "usage": json.loads(row["usage_json"] or "{}") or None,
            "session_id": row["session_id"],
            "created_at": row["created_at"],
        }
