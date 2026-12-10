"""EvalService — оценка качества RAG-конвейера.

Главная мысль для QA-аудитории: RAG — это продукт, и тестировать его
нужно как продукт. Датасет вопросов — это тест-кейсы; прогон — это
регрессионное тестирование; сравнение прогонов «до/после» — impact-анализ
изменения настроек (поменяли chunk_size — метрики изменились).

Метрики по каждому вопросу:
- retrieval hit@k — нашёл ли поиск чанки с ожидаемыми ключевыми словами
  (проверяет ПОИСК отдельно от генерации);
- keyword coverage — доля ожидаемых ключевых слов в ответе
  (проверяет ГЕНЕРАЦИЮ);
- refusal accuracy — для вопросов-ловушек (must_refuse): ответил ли
  ассистент ровно фразой-константой NOT_FOUND_PHRASE;
- latency — время ответа;
- tokens / cost — расход токенов и стоимость по таблице цен
  (config/prices.yaml), по каждому вопросу и суммарно за прогон.
"""

from __future__ import annotations

import csv
import io
import json
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from loguru import logger

from backend.app.core.constants import NOT_FOUND_PHRASE
from backend.app.core.errors import AppError, NotFoundError
from backend.app.models.db import Database
from backend.app.services.chat import llm_params


def answer_is_refusal(answer: str) -> bool:
    """Совпадает ли ответ с фразой-константой отказа.

    Допускаем только финальную точку и пробелы по краям — иначе отказ
    считается «нечестным» (модель что-то добавила от себя).
    """
    return answer.strip().rstrip(".") == NOT_FOUND_PHRASE


def parse_dataset(content: str, filename: str) -> list[dict[str, Any]]:
    """Разобрать датасет из YAML или CSV в список кейсов."""
    if filename.lower().endswith(".csv"):
        return _parse_csv(content)
    data = yaml.safe_load(content)
    if isinstance(data, dict):
        data = data.get("cases", [])
    if not isinstance(data, list) or not data:
        raise AppError(
            "Датасет пуст или имеет неверный формат.",
            hint="Ожидается YAML-список кейсов с полями id, question, "
                 "expected_keywords, must_refuse (см. eval/template.yaml).",
        )
    cases = []
    for i, raw in enumerate(data):
        cases.append(
            {
                "id": str(raw.get("id", i + 1)),
                "question": raw["question"],
                "expected_keywords": raw.get("expected_keywords", []) or [],
                "reference_answer": raw.get("reference_answer"),
                "must_refuse": bool(raw.get("must_refuse", False)),
            }
        )
    return cases


def _parse_csv(content: str) -> list[dict[str, Any]]:
    reader = csv.DictReader(io.StringIO(content))
    cases = []
    for i, row in enumerate(reader):
        keywords = (row.get("expected_keywords") or "").split(";")
        cases.append(
            {
                "id": str(row.get("id", i + 1)),
                "question": row["question"],
                "expected_keywords": [k.strip() for k in keywords if k.strip()],
                "reference_answer": row.get("reference_answer") or None,
                "must_refuse": (row.get("must_refuse") or "").strip().lower()
                in ("1", "true", "yes", "да"),
            }
        )
    return cases


class EvalService:
    def __init__(
        self,
        chat,          # ChatService
        search,        # SearchService (не используется напрямую, оставлен для расширений)
        db: Database,
        get_config,    # () -> AppConfig
        datasets_dir: Path = Path("eval"),
    ):
        self.chat = chat
        self.search = search
        self.db = db
        self.get_config = get_config
        self.datasets_dir = datasets_dir

    # ── датасеты ─────────────────────────────────────────────────────

    def builtin_datasets(self) -> list[str]:
        if not self.datasets_dir.exists():
            return []
        return sorted(
            p.stem for p in self.datasets_dir.iterdir()
            if p.suffix.lower() in (".yaml", ".yml", ".csv")
            and not p.stem.startswith("template")  # шаблон — для копирования
        )

    def load_builtin(self, name: str) -> list[dict[str, Any]]:
        for suffix in (".yaml", ".yml", ".csv"):
            path = self.datasets_dir / f"{name}{suffix}"
            if path.exists():
                return parse_dataset(path.read_text(encoding="utf-8"), path.name)
        raise NotFoundError(
            f"Встроенный датасет «{name}» не найден.",
            hint=f"Доступные: {', '.join(self.builtin_datasets()) or '(нет)'}",
        )

    # ── прогон ───────────────────────────────────────────────────────

    async def run(
        self,
        cases: list[dict[str, Any]],
        dataset_name: str,
        collection: str | None = None,
        repeat: int = 1,
    ) -> dict[str, Any]:
        """Прогнать датасет и сохранить отчёт в SQLite.

        repeat > 1: каждый вопрос задаётся N раз; в строке кейса появляются
        pass_rate, число разных наборов найденных чанков и trace_id каждого
        запуска. Кейс с pass_rate строго между 0 и 1 - нестабильный.
        """
        config = self.get_config()
        repeat = max(1, int(repeat))
        rows: list[dict[str, Any]] = []

        for case in cases:
            logger.info("Eval: {}", case["question"][:60])
            if repeat == 1:
                rows.append(await self._run_case(case, collection))
            else:
                runs = [await self._run_case(case, collection) for _ in range(repeat)]
                rows.append(self._merge_runs(runs))

        summary = self._summarize(rows)
        run_id = uuid.uuid4().hex
        run = {
            "id": run_id,
            "dataset_name": dataset_name,
            "created_at": datetime.now(UTC).isoformat(),
            "settings": {
                "chunk_size": config.chunking.chunk_size,
                "chunk_overlap": config.chunking.chunk_overlap,
                "embedding_model": config.embeddings.active_model,
                "retrieval_mode": config.retrieval.mode,
                "top_k": config.retrieval.top_k,
                "llm_provider": config.llm.provider,
                "llm_model": config.llm.model,
                "temperature": config.llm.temperature,
                "max_tokens": config.llm.max_tokens,
                "prompt_hash": llm_params(config)["prompt_hash"],
                "repeat": repeat,
            },
            "summary": summary,
            "rows": rows,
        }
        self.db.save_eval_run(run)
        return {**{k: v for k, v in run.items() if k != "id"}, "run_id": run_id}

    @staticmethod
    def _merge_runs(runs: list[dict[str, Any]]) -> dict[str, Any]:
        """Одна строка кейса из N запусков: первый запуск + статистика повторов."""
        passed = [bool(r["passed"]) for r in runs]
        chunk_sets = {tuple(r.get("chunk_ids") or []) for r in runs}
        merged = {k: v for k, v in runs[0].items() if k != "chunk_ids"}
        merged.update(
            passed=all(passed),
            repeat=len(runs),
            pass_rate=round(sum(passed) / len(passed), 3),
            distinct_chunk_sets=len(chunk_sets),
            runs=[
                {"trace_id": r["trace_id"], "passed": bool(r["passed"]),
                 "answer": r["answer"], "chunk_ids": r.get("chunk_ids") or []}
                for r in runs
            ],
            latency_ms=round(sum(r["latency_ms"] for r in runs) / len(runs), 1),
            prompt_tokens=sum(r.get("prompt_tokens") or 0 for r in runs),
            completion_tokens=sum(r.get("completion_tokens") or 0 for r in runs),
        )
        costs = [r.get("cost_usd") for r in runs]
        merged["cost_usd"] = (
            None if any(c is None for c in costs) else round(sum(costs), 6)
        )
        return merged

    async def _run_case(
        self, case: dict[str, Any], collection: str | None
    ) -> dict[str, Any]:
        started = time.perf_counter()
        answer = ""
        trace_id = None
        error_hint = None
        async for event in self.chat.ask(
            question=case["question"],
            session_id=f"eval-{uuid.uuid4().hex[:8]}",
            collection=collection,
            use_cache=False,  # eval всегда гоняет полный конвейер, без кэша
        ):
            if event["type"] == "token":
                answer += event["text"]
            elif event["type"] == "done":
                trace_id = event["trace_id"]
            elif event["type"] == "error":
                error_hint = f"{event['error']} {event.get('hint', '')}"
        latency_ms = (time.perf_counter() - started) * 1000
        answer = answer.strip()

        if error_hint:
            return {
                "case_id": case["id"], "question": case["question"],
                "answer": f"ОШИБКА: {error_hint}", "retrieval_hit": None,
                "keyword_coverage": None, "refused_correctly": None,
                "latency_ms": round(latency_ms, 1),
                "passed": False, "trace_id": trace_id, "chunk_ids": [],
                **self._trace_usage(trace_id),
            }

        retrieved_chunks = self._trace_chunks(trace_id)
        usage = self._trace_usage(trace_id)
        keywords = case["expected_keywords"]

        if case["must_refuse"]:
            refused = answer_is_refusal(answer)
            return {
                "case_id": case["id"], "question": case["question"], "answer": answer,
                "retrieval_hit": None, "keyword_coverage": None,
                "refused_correctly": refused,
                "latency_ms": round(latency_ms, 1), "passed": refused,
                "trace_id": trace_id, "chunk_ids": self._trace_chunk_ids(trace_id), **usage,
            }

        retrieval_hit = self._keywords_in_chunks(keywords, retrieved_chunks)
        coverage = self._keyword_coverage(keywords, answer)

        passed = bool(retrieval_hit) and (coverage is None or coverage >= 0.5)
        return {
            "case_id": case["id"], "question": case["question"], "answer": answer,
            "retrieval_hit": retrieval_hit, "keyword_coverage": coverage,
            "refused_correctly": None,
            "latency_ms": round(latency_ms, 1), "passed": passed,
            "trace_id": trace_id, "chunk_ids": self._trace_chunk_ids(trace_id), **usage,
        }

    def _trace_chunk_ids(self, trace_id: str | None) -> list[str]:
        if not trace_id:
            return []
        row = self.db.get_trace(trace_id)
        if row is None:
            return []
        chunks = json.loads(row["chunks_json"] or "[]")
        return [str(c.get("chunk_id") or "") for c in chunks]

    def _trace_usage(self, trace_id: str | None) -> dict[str, Any]:
        """Токены и стоимость вопроса - из usage его трейса."""
        empty = {"prompt_tokens": 0, "completion_tokens": 0, "cost_usd": None}
        if not trace_id:
            return empty
        row = self.db.get_trace(trace_id)
        if row is None:
            return empty
        usage = json.loads(row["usage_json"] or "{}") or {}
        return {
            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "completion_tokens": int(usage.get("completion_tokens") or 0),
            "cost_usd": usage.get("cost_usd"),
        }

    def _trace_chunks(self, trace_id: str | None) -> list[str]:
        if not trace_id:
            return []
        row = self.db.get_trace(trace_id)
        if row is None:
            return []
        chunks = json.loads(row["chunks_json"] or "[]")
        return [c.get("text", "") for c in chunks]

    @staticmethod
    def _keywords_in_chunks(keywords: list[str], chunk_texts: list[str]) -> bool | None:
        """retrieval hit: хотя бы одно ключевое слово встретилось в найденных чанках."""
        if not keywords:
            return None
        haystack = "\n".join(chunk_texts).lower()
        return any(keyword.lower() in haystack for keyword in keywords)

    @staticmethod
    def _keyword_coverage(keywords: list[str], answer: str) -> float | None:
        if not keywords:
            return None
        lowered = answer.lower()
        found = sum(1 for keyword in keywords if keyword.lower() in lowered)
        return round(found / len(keywords), 3)

    # ── агрегаты и отчёты ────────────────────────────────────────────

    @staticmethod
    def _summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
        def avg(values: list[float]) -> float | None:
            return round(sum(values) / len(values), 3) if values else None

        hits = [r["retrieval_hit"] for r in rows if r["retrieval_hit"] is not None]
        coverages = [r["keyword_coverage"] for r in rows if r["keyword_coverage"] is not None]
        refusals = [r["refused_correctly"] for r in rows if r["refused_correctly"] is not None]
        return {
            "total": len(rows),
            "retrieval_hit_rate": avg([1.0 if h else 0.0 for h in hits]),
            "keyword_coverage_avg": avg(coverages),
            "refusal_accuracy": avg([1.0 if r else 0.0 for r in refusals]),
            "passed_rate": avg([1.0 if r["passed"] else 0.0 for r in rows]) or 0,
            "avg_latency_ms": round(
                sum(r["latency_ms"] for r in rows) / len(rows), 1
            ) if rows else 0,
            **EvalService._cost_summary(rows),
        }

    @staticmethod
    def _cost_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
        """Сводка расхода за прогон: токены и стоимость.

        Если хотя бы у одного вопроса цена неизвестна (модели нет в таблице
        цен), total_cost_usd - нижняя оценка, а cost_complete = False.
        """
        prompt = sum(int(r.get("prompt_tokens") or 0) for r in rows)
        completion = sum(int(r.get("completion_tokens") or 0) for r in rows)
        costs = [r.get("cost_usd") for r in rows]
        known = [c for c in costs if c is not None]
        total = round(sum(known), 6) if known else None
        return {
            "total_prompt_tokens": prompt,
            "total_completion_tokens": completion,
            "total_cost_usd": total,
            "avg_cost_usd": round(total / len(rows), 6) if total is not None and rows else None,
            "cost_complete": len(known) == len(costs),
        }

    def list_reports(self) -> list[dict[str, Any]]:
        result = []
        for row in self.db.list_eval_runs():
            result.append(
                {
                    "run_id": row["id"],
                    "dataset_name": row["dataset_name"],
                    "created_at": row["created_at"],
                    "summary": json.loads(row["summary_json"]),
                }
            )
        return result

    def get_report(self, run_id: str) -> dict[str, Any]:
        row = self.db.get_eval_run(run_id)
        if row is None:
            raise NotFoundError("Отчёт не найден.", hint="Обновите список прогонов.")
        return {
            "run_id": row["id"],
            "dataset_name": row["dataset_name"],
            "created_at": row["created_at"],
            "settings": json.loads(row["settings_json"]),
            "summary": json.loads(row["summary_json"]),
            "rows": json.loads(row["results_json"]),
        }

    def export_markdown(self, run_id: str) -> str:
        report = self.get_report(run_id)
        summary = report["summary"]
        lines = [
            f"# Eval-отчёт: {report['dataset_name']}",
            f"Дата: {report['created_at']}",
            "",
            "## Настройки прогона",
            "```json",
            json.dumps(report["settings"], ensure_ascii=False, indent=2),
            "```",
            "",
            "## Сводка",
            f"- Всего вопросов: {summary['total']}",
            f"- Retrieval hit rate: {summary['retrieval_hit_rate']}",
            f"- Покрытие ключевых слов: {summary['keyword_coverage_avg']}",
            f"- Точность отказов: {summary['refusal_accuracy']}",
            f"- Пройдено: {summary['passed_rate']}",
            f"- Средняя латентность, мс: {summary['avg_latency_ms']}",
            f"- Токены (prompt / completion): {summary.get('total_prompt_tokens', 0)}"
            f" / {summary.get('total_completion_tokens', 0)}",
            f"- Стоимость прогона, USD: {_fmt(summary.get('total_cost_usd'))}"
            + ("" if summary.get("cost_complete", True) else " (часть моделей без цены)"),
            "",
            "## Детали",
            "| ID | Вопрос | Hit | Coverage | Отказ | Латентность, мс | Токены | USD | Пройден |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for row in report["rows"]:
            lines.append(
                f"| {row['case_id']} | {row['question'][:60]} "
                f"| {_fmt(row['retrieval_hit'])} | {_fmt(row['keyword_coverage'])} "
                f"| {_fmt(row['refused_correctly'])} | {row['latency_ms']} "
                f"| {(row.get('prompt_tokens') or 0) + (row.get('completion_tokens') or 0)} "
                f"| {_fmt(row.get('cost_usd'))} "
                f"| {'да' if row['passed'] else 'нет'} |"
            )
        return "\n".join(lines)


def _fmt(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "да" if value else "нет"
    return str(value)
