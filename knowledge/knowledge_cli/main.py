"""knowledge - командная строка базы знаний.

Работает поверх REST API backend (KNOWLEDGE_URL, по умолчанию
http://localhost:8000). Команды:

    knowledge status
    knowledge ingest ../product-docs [--collection serenity]
    knowledge search "минимальная сумма заказа" [--top-k 5] [--mode hybrid]
    knowledge ask "Сколько длится блокировка после 5 неудачных входов?"
    knowledge ask --batch questions.json --out answers.json
    knowledge ask --batch "$TRAINER/trainer/api/tasks/knowledge/questions" --out a.json
    knowledge eval serenity                 # набор из каталога EVAL_DIR backend
    knowledge eval my-set.yaml --out report.md
    knowledge eval serenity --repeat 5 --json --out report.json
    knowledge eval compare before.json after.json [--max-drop 0.05]
    knowledge trace list
    knowledge trace show <id>
    knowledge trace export <id> --format json [--out trace.json]
    knowledge generate list
    knowledge generate test_cases --set requirement=@req.md --use-docs
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import yaml

from knowledge_cli.client import KnowledgeClient, KnowledgeError, iter_documents
from knowledge_cli.compare import compare_reports

UPLOAD_BATCH = 20


def _out(text: str, path: str | None) -> None:
    if path:
        Path(path).write_text(text, encoding="utf-8")
        print(f"записано: {path}", file=sys.stderr)
    else:
        print(text)


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def _fmt_cost(value: Any) -> str:
    return "-" if value is None else f"${value:.6f}"


# ── status ───────────────────────────────────────────────────────────


def cmd_status(client: KnowledgeClient, args: argparse.Namespace) -> int:
    health = client.health()
    if args.json:
        print(_json(health))
        return 0
    llm, emb, index = health["llm"], health["embeddings"], health["index"]
    print(f"backend:     {client.base_url} (v{health['app_version']})")
    key = "" if not llm["key_required"] else (" ключ задан" if llm["key_set"] else " КЛЮЧ НЕ ЗАДАН")
    print(f"LLM:         {llm['provider']} / {llm['model']} ({llm['base_url']}){key}")
    print(f"эмбеддинги:  {emb['provider']} / {emb['model']}")
    stale = " - требуется переиндексация" if index["stale"] else ""
    print(f"индекс:      документов {index['documents']}, чанков {index['chunks']}{stale}")
    for collection in client.collections():
        print(f"  коллекция {collection['name']}: документов {collection['documents']}, "
              f"чанков {collection['chunks']}")
    return 0


# ── ingest ───────────────────────────────────────────────────────────


def cmd_ingest(client: KnowledgeClient, args: argparse.Namespace) -> int:
    root = Path(args.path)
    if not root.exists():
        raise KnowledgeError(f"Путь не найден: {root}")
    files = list(iter_documents(root))
    if not files:
        raise KnowledgeError(f"В {root} нет поддерживаемых документов.")
    print(f"Загружаю {len(files)} файлов из {root} в коллекцию «{args.collection}»")
    doc_ids: list[str] = []
    updated = 0
    errors: list[dict] = []
    for start in range(0, len(files), UPLOAD_BATCH):
        batch = [(name, path.read_bytes()) for name, path in files[start:start + UPLOAD_BATCH]]
        result = client.upload(batch, args.collection)
        doc_ids += [doc["id"] for doc in result["documents"]]
        updated += len(result["updated"])
        errors += result["errors"]
    print(f"  новых: {len(doc_ids)}, уже загруженных/обновлённых: {updated}, ошибок: {len(errors)}")
    for error in errors:
        print(f"  ! {error['filename']}: {error['error']}")
    if args.no_index:
        return 1 if errors else 0

    task_id = client.start_index(None, force=args.force)
    print("Индексация...", end="", flush=True)
    while True:
        progress = client.index_progress(task_id)
        if progress["status"] in ("done", "error"):
            break
        print(".", end="", flush=True)
        time.sleep(1)
    print()
    failed = [f for f in progress["files"] if f["status"] == "error"]
    done = [f for f in progress["files"] if f["status"] == "done"]
    skipped = [f for f in progress["files"] if f["status"] == "skipped"]
    print(f"  проиндексировано: {len(done)}, без изменений: {len(skipped)}, "
          f"ошибок: {len(failed)}")
    for file in failed:
        print(f"  ! {file['filename']}: {file['error']}")
    for file in progress["files"]:
        for warning in file.get("warnings") or []:
            print(f"  ~ {file['filename']}: {warning}")
    if progress["status"] == "error":
        raise KnowledgeError(progress.get("error") or "Индексация завершилась ошибкой.")
    return 1 if (failed or errors) else 0


# ── search ───────────────────────────────────────────────────────────


def cmd_search(client: KnowledgeClient, args: argparse.Namespace) -> int:
    result = client.search(args.query, top_k=args.top_k, mode=args.mode,
                           collection=args.collection)
    if args.json:
        print(_json(result))
        return 0
    for hit in result["results"]:
        where = hit["source_path"] or hit["filename"]
        extra = ", ".join(x for x in (hit.get("heading_path"), hit.get("issue_key")) if x)
        print(f"[{hit['rank']}] {hit['score']:.4f}  {where}" + (f"  ({extra})" if extra else ""))
        print(f"    chunk_id: {hit['chunk_id']}")
        text = " ".join(hit["text"].split())
        print(f"    {text[:args.width]}{'...' if len(text) > args.width else ''}")
    print(f"trace_id: {result['trace_id']}")
    return 0


# ── ask ──────────────────────────────────────────────────────────────


def _load_questions(source: str) -> list[dict]:
    """questions.json или URL, который отдаёт такой же JSON (например, вопросы тренажёра)."""
    if source.startswith(("http://", "https://")):
        import httpx

        try:
            response = httpx.get(source, timeout=30)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise KnowledgeError(f"Не удалось получить вопросы: {exc}") from exc
        data = response.json()
        path = source
    else:
        data = json.loads(Path(source).read_text(encoding="utf-8"))
        path = source
    if isinstance(data, dict):
        data = data.get("questions", [])
    questions = []
    for index, item in enumerate(data, start=1):
        if isinstance(item, str):
            item = {"id": str(index), "question": item}
        if "question" not in item:
            raise KnowledgeError(f"{path}: у элемента {index} нет поля question.")
        questions.append({"id": str(item.get("id", index)), "question": item["question"]})
    return questions


def cmd_ask(client: KnowledgeClient, args: argparse.Namespace) -> int:
    if args.batch:
        questions = _load_questions(args.batch)
        answers = []
        for number, item in enumerate(questions, start=1):
            print(f"[{number}/{len(questions)}] {item['question'][:70]}", file=sys.stderr)
            result = client.ask(item["question"], collection=args.collection,
                                session_id=f"batch-{item['id']}", use_cache=False)
            answers.append({"id": item["id"], "answer": result["answer"],
                            "refused": result["refused"], "trace_id": result["trace_id"]})
        _out(_json(answers), args.out)
        refused = sum(1 for a in answers if a["refused"])
        print(f"ответов: {len(answers)}, отказов: {refused}", file=sys.stderr)
        return 0
    if not args.question:
        raise KnowledgeError("Передайте вопрос или --batch questions.json.")
    result = client.ask(args.question, collection=args.collection, no_rag=args.no_rag)
    if args.json:
        _out(_json(result), args.out)
        return 0
    print(result["answer"])
    if result["citations"]:
        print("\nИсточники:")
        for citation in result["citations"]:
            print(f"  [{citation['number']}] {citation['filename']}"
                  + (f", {citation['heading_path']}" if citation.get("heading_path") else ""))
    usage = result["usage"]
    print(f"\ntrace_id: {result['trace_id']}  токены: {usage['prompt_tokens']}+"
          f"{usage['completion_tokens']}  стоимость: {_fmt_cost(usage.get('cost_usd'))}")
    return 0


# ── eval ─────────────────────────────────────────────────────────────


def _parse_cases(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".csv":
        import csv
        import io

        rows = csv.DictReader(io.StringIO(text))
        return [
            {"id": row.get("id") or str(i), "question": row["question"],
             "expected_keywords": [k.strip() for k in (row.get("expected_keywords") or "")
                                   .split(";") if k.strip()],
             "reference_answer": row.get("reference_answer") or None,
             "must_refuse": (row.get("must_refuse") or "").strip().lower()
             in ("1", "true", "yes", "да")}
            for i, row in enumerate(rows, start=1)
        ]
    data = yaml.safe_load(text)
    if isinstance(data, dict):
        data = data.get("cases", [])
    return [{"id": str(case.get("id", i)), **{k: v for k, v in case.items() if k != "id"}}
            for i, case in enumerate(data or [], start=1)]


def _load_report(path: str) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise KnowledgeError(f"Не удалось прочитать отчёт {path}: {exc}") from exc
    if not isinstance(data, dict) or "summary" not in data or "rows" not in data:
        raise KnowledgeError(f"{path}: это не eval-отчёт (нет summary и rows). "
                             "Сохраните отчёт так: knowledge eval <набор> --json --out report.json")
    return data


def cmd_eval_compare(args: argparse.Namespace) -> int:
    if len(args.files) != 2:
        raise KnowledgeError("Использование: knowledge eval compare <до.json> <после.json> "
                             "[--max-drop 0.05]")
    result = compare_reports(_load_report(args.files[0]), _load_report(args.files[1]),
                             args.max_drop)
    if args.json:
        print(_json(result))
    else:
        for m in result["metrics"]:
            mark = "  <- просела" if m["dropped"] else ""
            delta = "-" if m["delta"] is None else f"{m['delta']:+}"
            print(f"  {m['title']:<28} {m['before']!s:>10} -> {m['after']!s:<10} "
                  f"({delta}){mark}")
        changed = "; ".join(f"{k}: {a} -> {b}"
                            for k, (a, b) in result["settings_changed"].items())
        print("settings: " + (changed or "без изменений"))
        print("сломались: " + (", ".join(result["broken"]) or "-"))
        print("починились: " + (", ".join(result["fixed"]) or "-"))
        if result["only_before"] or result["only_after"]:
            print("наборы кейсов разные: только в before "
                  f"{result['only_before']}, только в after {result['only_after']}")
    if result["regressed"]:
        print(f"БЛОК: метрика просела больше чем на {args.max_drop}", file=sys.stderr)
        return 1
    print(f"OK: просадок больше {args.max_drop} нет", file=sys.stderr)
    return 0


def cmd_eval(client: KnowledgeClient, args: argparse.Namespace) -> int:
    if args.dataset == "compare":
        return cmd_eval_compare(args)
    if not args.dataset:
        names = client.eval_datasets()
        print("Наборы в каталоге EVAL_DIR backend: " + (", ".join(names) or "(нет)"))
        print("Запуск: knowledge eval <имя> или knowledge eval path/to/set.yaml")
        return 0
    path = Path(args.dataset)
    if path.is_file():
        body = {"cases": _parse_cases(path), "dataset_name": path.stem}
    else:
        body = {"dataset": args.dataset}
    print(f"Прогон eval «{body.get('dataset') or body['dataset_name']}»...", file=sys.stderr)
    if args.repeat > 1:
        body["repeat"] = args.repeat
    report = client.run_eval(collection=args.collection, **body)
    if args.json:
        _out(_json(report), args.out)
    else:
        summary = report["summary"]
        rows = [
            ("вопросов", summary["total"]),
            ("retrieval hit rate", summary["retrieval_hit_rate"]),
            ("keyword coverage", summary["keyword_coverage_avg"]),
            ("refusal accuracy", summary["refusal_accuracy"]),
            ("passed rate", summary["passed_rate"]),
            ("средняя латентность, мс", summary["avg_latency_ms"]),
            ("токены prompt / completion",
             f"{summary['total_prompt_tokens']} / {summary['total_completion_tokens']}"),
            ("стоимость прогона", _fmt_cost(summary["total_cost_usd"])
             + ("" if summary.get("cost_complete", True) else " (не все модели в таблице цен)")),
        ]
        for name, value in rows:
            print(f"  {name:<28} {'-' if value is None else value}")
        failed = [r for r in report["rows"] if not r["passed"]]
        for row in failed:
            print(f"  x {row['case_id']}: {row['question'][:60]}  (trace {row['trace_id']})")
        if args.repeat > 1:
            for row in report["rows"]:
                rate = row.get("pass_rate")
                if rate is not None and 0 < rate < 1:
                    print(f"  ~ {row['case_id']}: нестабилен, pass rate {rate}, "
                          f"наборов чанков {row.get('distinct_chunk_sets')}")
        print(f"run_id: {report['run_id']}")
        if args.out:
            _out(client.eval_markdown(report["run_id"]), args.out)
    return 0


# ── trace ────────────────────────────────────────────────────────────


def cmd_trace(client: KnowledgeClient, args: argparse.Namespace) -> int:
    if args.action == "list":
        for item in client.traces(args.limit):
            print(f"{item['id']}  {item['created_at'][:19]}  {item['kind']:<9} "
                  f"{item['total_ms']:>8.1f} мс  {(item['question'] or '')[:60]}")
        return 0
    if not args.trace_id:
        raise KnowledgeError("Укажите id трейса.")
    trace = client.trace(args.trace_id)
    if args.action == "export":
        if args.format != "json":
            raise KnowledgeError("Поддерживается только --format json.")
        _out(_json(trace), args.out)
        return 0
    print(f"трейс {trace['id']} ({trace['kind']}), {trace['created_at']}")
    print(f"вопрос: {trace['question']}")
    if trace.get("rewritten_query"):
        print(f"переписан: {trace['rewritten_query']}")
    for stage in trace["stages"]:
        print(f"  {stage['duration_ms']:>9.1f} мс  {stage['name']}")
    print("чанки в контексте:")
    for chunk in trace["chunks"]:
        source = chunk.get("source_path") or chunk["filename"]
        print(f"  [{chunk['rank']}] {chunk['chunk_id']}  {source}")
    usage = trace.get("usage") or {}
    if usage:
        print(f"токены: {usage.get('prompt_tokens')}+{usage.get('completion_tokens')}  "
              f"модель: {usage.get('model')}  стоимость: {_fmt_cost(usage.get('cost_usd'))}")
    if args.prompt and trace.get("final_prompt"):
        print("\n" + trace["final_prompt"])
    if trace.get("answer"):
        print(f"\nответ:\n{trace['answer']}")
    return 0


# ── generate ─────────────────────────────────────────────────────────


def _parse_values(pairs: list[str]) -> dict[str, str]:
    values = {}
    for pair in pairs:
        if "=" not in pair:
            raise KnowledgeError(f"--set ожидает имя=значение, получено: {pair}")
        name, value = pair.split("=", 1)
        if value.startswith("@"):
            value = Path(value[1:]).read_text(encoding="utf-8")
        values[name.strip()] = value
    return values


def cmd_generate(client: KnowledgeClient, args: argparse.Namespace) -> int:
    if args.generator in (None, "list"):
        for gen in client.generators():
            fields = ", ".join(
                f"{f['name']}{'*' if f.get('required') else ''}" for f in gen["inputs"]
            )
            docs = " [+документы]" if gen["use_docs"] else ""
            print(f"{gen['id']:<14} {gen['title']}{docs}\n{'':<14} поля: {fields}")
        return 0
    result = client.generate(args.generator, values=_parse_values(args.set or []),
                             use_docs=args.use_docs, collection=args.collection)
    if args.json:
        _out(_json(result), args.out)
        return 0
    for notice in result["notices"]:
        print(f"# {notice}", file=sys.stderr)
    _out(result["output"], args.out)
    usage = result.get("usage") or {}
    print(f"trace_id: {result['trace_id']}  токены: {usage.get('prompt_tokens', 0)}+"
          f"{usage.get('completion_tokens', 0)}  стоимость: {_fmt_cost(usage.get('cost_usd'))}",
          file=sys.stderr)
    return 0


# ── разбор аргументов ────────────────────────────────────────────────


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="knowledge", description="CLI базы знаний QA.GURU AI Workbench",
    )
    parser.add_argument("--url", help="адрес backend (по умолчанию $KNOWLEDGE_URL или "
                                      "http://localhost:8000)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("status", help="состояние backend, LLM и индекса")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("ingest", help="загрузить и проиндексировать файл или каталог")
    p.add_argument("path")
    p.add_argument("--collection", default="default")
    p.add_argument("--no-index", action="store_true", help="только загрузить")
    p.add_argument("--force", action="store_true", help="переиндексировать всё заново")
    p.set_defaults(func=cmd_ingest)

    p = sub.add_parser("search", help="поиск чанков")
    p.add_argument("query")
    p.add_argument("--top-k", type=int, default=5)
    p.add_argument("--mode", choices=["hybrid", "vector", "bm25"], default="hybrid")
    p.add_argument("--collection")
    p.add_argument("--width", type=int, default=200, help="длина превью текста")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("ask", help="вопрос ассистенту (по документам)")
    p.add_argument("question", nargs="?")
    p.add_argument("--batch", help="questions.json ([{id, question}]) или URL с таким JSON")
    p.add_argument("--out", help="файл результата (для --batch - answers.json)")
    p.add_argument("--collection")
    p.add_argument("--no-rag", action="store_true", help="спросить модель без документов")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_ask)

    p = sub.add_parser("eval", help="прогон eval-набора")
    p.add_argument("dataset", nargs="?",
                   help="имя набора в EVAL_DIR backend, путь к файлу или compare")
    p.add_argument("files", nargs="*", help="для compare: отчёт до и отчёт после (JSON)")
    p.add_argument("--repeat", type=int, default=1, metavar="N",
                   help="задать каждый вопрос N раз (стабильность ответов)")
    p.add_argument("--max-drop", type=float, default=0.05,
                   help="compare: допустимое падение метрики (по умолчанию 0.05)")
    p.add_argument("--collection")
    p.add_argument("--out", help="markdown-отчёт (или JSON с --json)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_eval)

    p = sub.add_parser("trace", help="трейсы запросов")
    p.add_argument("action", choices=["list", "show", "export"])
    p.add_argument("trace_id", nargs="?")
    p.add_argument("--format", default="json")
    p.add_argument("--out")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--prompt", action="store_true", help="show: напечатать итоговый промпт")
    p.set_defaults(func=cmd_trace)

    p = sub.add_parser("generate", help="генераторы (list или запуск по id)")
    p.add_argument("generator", nargs="?")
    p.add_argument("--set", action="append", metavar="ПОЛЕ=ЗНАЧЕНИЕ",
                   help="значение поля; ПОЛЕ=@файл - из файла")
    p.add_argument("--use-docs", action="store_true", help="подмешать фрагменты из базы знаний")
    p.add_argument("--collection")
    p.add_argument("--out")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_generate)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    client = KnowledgeClient(args.url)
    try:
        return args.func(client, args) or 0
    except KnowledgeError as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 2
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
