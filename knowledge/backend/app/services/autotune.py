"""AutotuneService — автоподбор настроек RAG по мотивам autoresearch-петли.

Идея (Карпаты): мутируемый «геном» + неизменяемая метрика + keep/discard.
У нас геном — профиль настроек retrieval/chunking, метрика — ЗАМОРОЖЕННЫЙ
eval-датасет (фиксируется в момент старта: менять мерило в ходе оптимизации
нельзя, иначе получится подгонка под метрику), селекция — оставить
изменение, только если суммарный балл строго вырос.

Стратегия — покоординатный спуск по осмысленной сетке значений: без LLM-
мутаций, детерминированно и дёшево. Каждый эксперимент = (применить
настройку → при необходимости переиндексировать → прогнать датасет).
Бюджет экспериментов жёсткий: каждый прогон стоит денег (эмбеддинги + LLM).

Уроки оригинала учтены:
- метрика заморожена на весь цикл;
- бесконечных циклов нет — только бюджет;
- решения «keep» на маленьких датасетах шумны, поэтому keep только
  при СТРОГОМ улучшении балла.
"""

from __future__ import annotations

import asyncio
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from loguru import logger

from backend.app.core.errors import AppError

# Пространство поиска: параметр → секция настроек и осмысленные значения.
# Порядок отражает ожидаемое влияние на качество.
SEARCH_SPACE: list[tuple[str, str, list[Any]]] = [
    ("chunk_size", "chunking", [300, 500, 700, 1000]),
    ("mode", "retrieval", ["hybrid", "vector", "bm25"]),
    ("top_k", "retrieval", [3, 5, 8]),
    ("chunk_overlap", "chunking", [50, 100, 200]),
    ("use_mmr", "retrieval", [False, True]),
]

# Параметры, требующие переиндексации (входят в отпечаток индекса)
REINDEX_PARAMS = {"chunk_size", "chunk_overlap"}


def score_of(summary: dict[str, Any]) -> float:
    """Единый балл эксперимента: сперва «пройдено», затем качество слоёв."""
    passed = summary.get("passed_rate") or 0.0
    hit = summary.get("retrieval_hit_rate") or 0.0
    coverage = summary.get("keyword_coverage_avg") or 0.0
    return round(passed + 0.1 * hit + 0.1 * coverage, 4)


@dataclass
class Experiment:
    param: str
    value: Any
    score: float | None = None
    kept: bool = False
    run_id: str | None = None
    error: str | None = None


@dataclass
class AutotuneTask:
    task_id: str
    status: str = "pending"  # pending|running|done|error
    stage: str = ""
    baseline_score: float | None = None
    best_score: float | None = None
    experiments: list[Experiment] = field(default_factory=list)
    best_config: dict[str, Any] = field(default_factory=dict)
    started_at: str | None = None
    finished_at: str | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "status": self.status,
            "stage": self.stage,
            "baseline_score": self.baseline_score,
            "best_score": self.best_score,
            "experiments": [vars(e) for e in self.experiments],
            "best_config": self.best_config,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "error": self.error,
        }


class AutotuneService:
    def __init__(self, settings_service, ingestion, eval_service, db,
                 search_space: list[tuple[str, str, list[Any]]] | None = None):
        self.settings = settings_service
        self.ingestion = ingestion
        self.eval = eval_service
        self.db = db
        self.search_space = search_space or SEARCH_SPACE
        self._tasks: dict[str, AutotuneTask] = {}
        self._lock = threading.Lock()

    # ── публичный интерфейс ──────────────────────────────────────────

    def start(self, dataset: str, collection: str | None,
              max_experiments: int = 8) -> str:
        cases = self.eval.load_builtin(dataset)  # замораживаем датасет сейчас
        if self.db.counts()["documents"] == 0:
            raise AppError(
                "Нечего настраивать: документы не загружены.",
                hint="Загрузите и проиндексируйте документы, затем запускайте "
                     "автоподбор.",
            )
        task = AutotuneTask(task_id=uuid.uuid4().hex)
        with self._lock:
            self._tasks[task.task_id] = task
        thread = threading.Thread(
            target=self._run,
            args=(task, cases, dataset, collection, max_experiments),
            daemon=True,
        )
        thread.start()
        return task.task_id

    def progress(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            task = self._tasks.get(task_id)
        if task is None:
            raise AppError(
                "Задача автоподбора не найдена.",
                hint="Возможно, backend перезапускался. Запустите автоподбор заново.",
                status_code=404,
            )
        return task.to_dict()

    # ── петля ────────────────────────────────────────────────────────

    def _run(self, task: AutotuneTask, cases: list[dict[str, Any]],
             dataset: str, collection: str | None, max_experiments: int) -> None:
        task.status = "running"
        task.started_at = datetime.now(UTC).isoformat()
        try:
            # Базовая линия на текущих настройках
            task.stage = "Базовый прогон"
            baseline = self._experiment(cases, f"{dataset} (autotune)", collection)
            task.baseline_score = task.best_score = baseline
            spent = 1

            for param, section, values in self.search_space:
                if spent >= max_experiments:
                    break
                current = getattr(getattr(self.settings.config, section), param)
                for value in values:
                    if value == current or spent >= max_experiments:
                        continue
                    task.stage = f"Эксперимент: {param} = {value}"
                    experiment = Experiment(param=param, value=value)
                    task.experiments.append(experiment)
                    previous = current
                    try:
                        self.settings.update({section: {param: value}})
                        if param in REINDEX_PARAMS:
                            self._reindex()
                        score = self._experiment(
                            cases, f"{dataset} (autotune)", collection
                        )
                        experiment.score = score
                        spent += 1
                        if score > task.best_score:  # строго лучше — иначе шум
                            experiment.kept = True
                            task.best_score = score
                            current = value
                            logger.info("Autotune KEEP {}={} (балл {})",
                                        param, value, score)
                        else:
                            self.settings.update({section: {param: previous}})
                            if param in REINDEX_PARAMS:
                                self._reindex()
                            logger.info("Autotune DISCARD {}={} (балл {})",
                                        param, value, score)
                    except AppError as exc:
                        experiment.error = f"{exc.message} {exc.hint}".strip()
                        self.settings.update({section: {param: previous}})

            task.best_config = self.settings.export_profile()
            task.stage = "Готово"
            task.status = "done"
        except AppError as exc:
            task.status = "error"
            task.error = f"{exc.message} {exc.hint}".strip()
        except Exception as exc:
            logger.exception("Автоподбор упал")
            task.status = "error"
            task.error = str(exc)
        finally:
            task.finished_at = datetime.now(UTC).isoformat()

    def _experiment(self, cases: list[dict[str, Any]], dataset_name: str,
                    collection: str | None) -> float:
        """Один эксперимент: прогнать замороженный датасет, вернуть балл."""
        report = asyncio.run(self.eval.run(
            cases, dataset_name=dataset_name, collection=collection
        ))
        return score_of(report["summary"])

    def _reindex(self) -> None:
        """Полная переиндексация и ожидание её завершения."""
        task_id = self.ingestion.start(None, force=True)
        deadline = time.time() + 30 * 60
        while time.time() < deadline:
            progress = self.ingestion.progress(task_id)
            if progress["status"] == "done":
                return
            if progress["status"] == "error":
                raise AppError(
                    f"Переиндексация в ходе автоподбора упала: {progress['error']}",
                    hint="Смотрите страницу «Документы» и логи backend.",
                )
            time.sleep(2)
        raise AppError("Переиндексация не завершилась за 30 минут.",
                       hint="Уменьшите объём документов или бюджет экспериментов.")
