"""ИИ-триаж падений автотестов - командная строка.

    report -> parse -> enrich (код теста + контракт из OpenAPI)
           -> triage (модель, structured output + Pydantic; кэш по отпечатку)
           -> group (детерминированный отпечаток: одна причина - один инцидент)
           -> export (verdicts.json, triage.md, triage.html, issues.json [+ трекер])

Запуск (из каталога triage/):
    uv run triage ../reports/allure-results          # Allure любого языка
    uv run triage build/test-results/test            # JUnit от Gradle (каталог)
    uv run triage target/surefire-reports            # JUnit от Maven (каталог)
    uv run triage report.xml --dump-context          # пакеты контекста, без модели
    uv run triage report.xml --no-enrich             # без кода и контракта
    uv run triage report.xml --escalate              # спорные - второй моделью
    uv run triage report.xml --file-issues           # + черновики в трекер (TRACKER)
    uv run triage compare old-run new-run            # новые / починилось / повторяются
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from analyzer.cache import VerdictCache, cache_key
from analyzer.config import REPO_ROOT, TRIAGE_ROOT, Config, load_config
from analyzer.enrich import build_context, enrich, load_spec
from analyzer.export import (
    build_issues,
    file_issues,
    verdict_rows,
    write_triage_html,
    write_triage_md,
)
from analyzer.group import compare, compare_markdown, failure_fingerprint, group, snapshot
from analyzer.llm import LLMClient, LLMError, TriageResult, Usage
from analyzer.parse import ReportError, load_report
from analyzer.schema import Verdict

PROMPT_PATH = TRIAGE_ROOT / "analyzer" / "prompt.md"

_ANSI = {"продукт": "31", "код_автотеста": "33", "инфраструктура": "34",
         "инструментарий": "35", "flaky": "36", "dim": "2", "bold": "1"}
_USE_COLOR = sys.stdout.isatty() and not os.getenv("NO_COLOR")


def paint(text: str, key: str) -> str:
    if not _USE_COLOR or key not in _ANSI:
        return text
    return f"\033[{_ANSI[key]}m{text}\033[0m"


def default_report() -> Path:
    reports = REPO_ROOT / "reports"
    for candidate in (reports / "allure-results", reports / "junit.xml"):
        if candidate.exists():
            return candidate
    return REPO_ROOT / "reports" / "allure-results"


def make_client(config: Config, prompt: str):
    if config.llm.provider == "fake":
        from analyzer.fake import FakeTriageClient

        return FakeTriageClient()
    return LLMClient.from_config(config.llm, prompt)


def price_table(config: Config) -> dict:
    """Цены из таблицы knowledge (config/prices.yaml), если она есть."""
    try:
        import yaml

        data = yaml.safe_load(config.prices_path.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        return {}
    return data


def cost_of(usages: list[Usage], provider: str, prices: dict) -> float | None:
    import fnmatch

    if provider in (prices.get("providers") or {}):
        return 0.0
    total = 0.0
    models = prices.get("models") or {}
    for usage in usages:
        price = models.get(usage.model) or next(
            (p for pattern, p in models.items()
             if "*" in pattern and fnmatch.fnmatchcase(usage.model, pattern)), None)
        if price is None:
            return None
        total += (usage.prompt_tokens * price["input"]
                  + usage.completion_tokens * price["output"]) / 1e6
    return round(total, 6)


# ── run ──────────────────────────────────────────────────────────────


def run(args: argparse.Namespace) -> int:
    config = load_config()
    if args.provider:
        from analyzer.config import llm_config

        config.llm = llm_config({**os.environ, "LLM_PROVIDER": args.provider,
                                 **({"LLM_MODEL": args.model} if args.model else {})})
    elif args.model:
        config.llm.model = args.model
    if args.openapi:
        config.openapi_path = Path(args.openapi).resolve()
    if args.tests_dir:
        config.tests_dirs = [Path(p).resolve() for p in args.tests_dir]
    if args.tracker:
        config.tracker = args.tracker
    out_dir = Path(args.out).resolve() if args.out else config.out_dir

    report = Path(args.report).resolve() if args.report else default_report()
    fmt, failures = load_report(report)
    print(f"[i] Вход: {paint(fmt, 'bold')} - {report}")
    print(f"[1/4] Падений в отчёте: {paint(str(len(failures)), 'bold')}")
    if not failures:
        print(paint("[i] Прогон зелёный - триажить нечего.", "dim"))
        return 0

    spec = {} if args.no_enrich else load_spec(config.openapi_path)
    if not args.no_enrich:
        if not spec:
            print(paint(f"[i] OpenAPI не найден ({config.openapi_path}) - без контрактов", "dim"))
        for f in failures:
            enrich(f, spec, config.tests_dirs)

    if args.dump_context:
        for f in failures:
            print(paint(f"\n{'=' * 70}\nКОНТЕКСТ -> {f.test}\n{'=' * 70}", "bold"))
            print(build_context(f))
        print(paint("\n[i] --dump-context: модель не вызывалась.", "dim"))
        return 0

    prompt = PROMPT_PATH.read_text(encoding="utf-8")
    try:
        client = make_client(config, prompt)
    except LLMError as err:
        print(f"[!] {err}", file=sys.stderr)
        return 2
    cache = VerdictCache(config.cache_path, enabled=not args.no_cache)
    mode = "без enrich" if args.no_enrich else "+enrich"
    hard = f" -> {client.model_hard}" if args.escalate else ""
    print(f"[2/4] Триаж: {config.llm.provider} / {client.model}{hard} ({mode})")

    verdicts: list[Verdict] = []
    results: list[TriageResult] = []
    fingerprints: list[str] = []
    fallbacks = 0
    for f in failures:
        fp = failure_fingerprint(f)
        fingerprints.append(fp)
        key = cache_key(fp, client.model, prompt, not args.no_enrich)
        cached = cache.get(key)
        if cached is not None:
            verdict = cached.model_copy(update={"test": f.test})
            note = paint(" (кэш)", "dim")
        else:
            try:
                result = client.triage(build_context(f), escalate=args.escalate)
            except LLMError as err:
                cache.save()
                print(f"[!] Модель недоступна на «{f.test}»: {err}", file=sys.stderr)
                return 2
            verdict = result.verdict.model_copy(update={"test": f.test})
            results.append(result)
            if result.fallback:
                fallbacks += 1
                note = paint(" (модель не дала ответ по схеме - нужен человек)", "dim")
            else:
                cache.put(key, verdict)
                note = paint(" ^hard", "dim") if result.escalated else ""
        verdicts.append(verdict)
        mark = "!" if verdict.needs_human else " "
        print(f"  {mark} {paint(f'{verdict.category.value:14s}', verdict.category.value)} "
              f"{verdict.confidence:.2f}  {f.test}{note}")
    cache.save()

    groups = group(failures, verdicts)
    print(f"[3/4] Инцидентов после группировки: {paint(str(len(groups)), 'bold')} "
          f"(из {len(failures)} падений)")

    out_dir.mkdir(parents=True, exist_ok=True)
    meta = {"report": str(report), "format": fmt, "model": client.model, "cached": cache.hits}
    rows = verdict_rows(failures, verdicts, groups, fingerprints)
    (out_dir / "verdicts.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2),
                                           encoding="utf-8")
    write_triage_md(groups, len(failures), out_dir / "triage.md", meta)
    write_triage_html(groups, len(failures), out_dir / "triage.html", meta)
    issues = build_issues(groups)
    (out_dir / "issues.json").write_text(json.dumps(issues, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
    print(f"[4/4] {out_dir}: triage.md, triage.html, verdicts.json, issues.json "
          f"({len(issues)} черновиков)")

    usages = [u for r in results for u in r.usages]
    prompt_t = sum(u.prompt_tokens for u in usages)
    completion_t = sum(u.completion_tokens for u in usages)
    cost = cost_of(usages, config.llm.provider, price_table(config))
    print(paint(
        f"[i] Расход: {len(usages)} вызовов модели, из кэша {cache.hits}, токенов "
        f"{prompt_t + completion_t} (prompt {prompt_t} / completion {completion_t}), "
        f"стоимость {'-' if cost is None else f'${cost:.4f}'}, "
        f"эскалаций {sum(1 for r in results if r.escalated)}, "
        f"вердиктов-заглушек {fallbacks}", "dim"))

    if args.file_issues:
        print(f"[i] Трекер ({config.tracker}):")
        for line in file_issues(issues, config):
            print(f"  {line}")
    else:
        print(paint("[i] Черновики багов не заводились: посмотрите triage.md, затем "
                    "--file-issues", "dim"))
    return 0


# ── compare ──────────────────────────────────────────────────────────


def run_compare(args: argparse.Namespace) -> int:
    config = load_config()
    old, new = snapshot(Path(args.old)), snapshot(Path(args.new))
    result = compare(old, new)
    out_dir = Path(args.out).resolve() if args.out else config.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "compare.json").write_text(json.dumps(result, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    markdown = compare_markdown(result)
    (out_dir / "compare.md").write_text(markdown, encoding="utf-8")
    print(markdown)
    print(f"[i] {out_dir}: compare.md, compare.json")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="triage", description="ИИ-триаж падений автотестов")
    parser.add_argument("report", nargs="?",
                        help="junit.xml, каталог junit-отчётов (Gradle/Maven) или "
                             "allure-results; по умолчанию ../reports/allure-results")
    parser.add_argument("--dump-context", action="store_true",
                        help="показать пакеты контекста и выйти (модель не вызывается)")
    parser.add_argument("--no-enrich", action="store_true",
                        help="без кода теста и контракта в контексте")
    parser.add_argument("--escalate", action="store_true",
                        help="спорные вердикты переспросить моделью LLM_MODEL_HARD")
    parser.add_argument("--file-issues", action="store_true",
                        help="завести черновики багов в трекер (TRACKER)")
    parser.add_argument("--no-cache", action="store_true", help="не использовать кэш вердиктов")
    parser.add_argument("--out", help="каталог результатов (по умолчанию triage/output)")
    parser.add_argument("--openapi", help="путь к OpenAPI (переопределяет OPENAPI_PATH)")
    parser.add_argument("--tests-dir", action="append",
                        help="каталог исходников тестов (можно несколько)")
    parser.add_argument("--tracker", choices=["none", "serenity", "http", "jira"])
    parser.add_argument("--provider", help="провайдер модели (переопределяет LLM_PROVIDER)")
    parser.add_argument("--model", help="модель (переопределяет LLM_MODEL)")
    parser.set_defaults(func=run)
    return parser


def build_compare_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="triage compare",
        description="Сравнить два прогона: новые падения / починилось / повторяются",
    )
    parser.add_argument("old", help="прошлый прогон: отчёт или его verdicts.json")
    parser.add_argument("new", help="текущий прогон: отчёт или его verdicts.json")
    parser.add_argument("--out", help="каталог для compare.md / compare.json")
    parser.set_defaults(func=run_compare)
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "compare":
        args = build_compare_parser().parse_args(argv[1:])
    else:
        args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (ReportError, ValueError) as err:
        print(f"[!] {err}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\n[i] Прервано (Ctrl+C).", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
