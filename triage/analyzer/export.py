"""Стадия export: triage.md, triage.html, verdicts.json, issues.json и трекеры.

verdicts.json - список вердиктов (поля analyzer/schema.py:Verdict) плюс
incident (id инцидента: у падений одной первопричины он общий)
и fingerprint (отпечаток падения для сравнения прогонов и кэша).

Трекер (TRACKER): none - только issues.json; serenity - POST /trainer/api/issues
тренажёра с заголовком X-Trainer-Token (TRAINER_TOKEN); http - POST черновика
JSON-ом на ISSUES_URL; jira - Jira REST API v2 (JIRA_URL,
JIRA_PROJECT, JIRA_USER, JIRA_TOKEN). Черновики заводятся только по флагу
--file-issues, после того как человек посмотрел triage.md.
"""

from __future__ import annotations

import html
import re
from pathlib import Path

import requests

from analyzer.config import Config

CATEGORY_ORDER = ["продукт", "код_автотеста", "инфраструктура", "инструментарий", "flaky"]

# Черновик бага заводится, только если вердикт уверенный и не спорный
ISSUE_CONFIDENCE = 0.6


def short(test: str) -> str:
    return re.split(r"[#:.]", test)[-1] or test


def verdict_rows(failures, verdicts, groups, fingerprints) -> list[dict]:
    incident_of = {}
    for incident, g in groups.items():
        for test in g["tests"]:
            incident_of.setdefault(test, incident)
    rows = []
    for f, v, fp in zip(failures, verdicts, fingerprints, strict=True):
        rows.append({**v.model_dump(mode="json"), "test": f.test,
                     "incident": incident_of[f.test], "fingerprint": fp})
    return rows


def write_triage_md(groups: dict, total_failed: int, out: Path, meta: dict | None = None) -> None:
    """Сводка к стендапу: сгруппирована по категориям, ⚠ у needs_human."""
    lines = [
        "# Триаж прогона",
        "",
        f"Красных тестов: **{total_failed}**, причин после группировки: **{len(groups)}**",
        "",
    ]
    if meta:
        lines += [f"Отчёт: `{meta.get('report')}` ({meta.get('format')}), модель: "
                  f"{meta.get('model')}, из кэша: {meta.get('cached', 0)}", ""]
    for category in CATEGORY_ORDER:
        chunk = [(i, g) for i, g in groups.items() if g["verdict"].category.value == category]
        if not chunk:
            continue
        lines.append(f"## {category} - причин: {len(chunk)}")
        lines.append("")
        for incident, g in chunk:
            v = g["verdict"]
            flag = " (**needs_human**)" if v.needs_human else ""
            lines += [
                f"### {incident}: {v.root_cause}{flag}",
                f"- тесты ({len(g['tests'])}): {', '.join(g['tests'])}",
                f"- уверенность: {v.confidence:.2f}",
                f"- улики: {v.evidence}",
                f"- действие: {v.suggested_action}",
                "",
            ]
    out.write_text("\n".join(lines), encoding="utf-8")


_HTML_COLORS = {
    "продукт": "#e5484d",
    "код_автотеста": "#f76b15",
    "инфраструктура": "#3e63dd",
    "инструментарий": "#8e4ec6",
    "flaky": "#e0a800",
}

_HTML_STYLE = """
:root{--bg:#f4f5fb;--card:#fff;--fg:#1a1a2e;--muted:#6b7280;--line:#e6e8f0;--accent:#4f46e5}
@media(prefers-color-scheme:dark){:root{--bg:#0f1117;--card:#181b24;--fg:#e6e7ee;--muted:#9aa0ac;--line:#272b36;--accent:#8b8aff}}
*{box-sizing:border-box}
body{font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;margin:0;background:var(--bg);color:var(--fg);line-height:1.5}
header{position:sticky;top:0;z-index:5;background:var(--accent);color:#fff;padding:18px 32px;box-shadow:0 2px 12px rgba(0,0,0,.18)}
header h1{margin:0;font-size:21px}
header .sub{opacity:.92;font-size:13.5px;margin-top:4px}
main{max-width:960px;margin:0 auto;padding:22px 20px 60px}
.tiles{display:flex;flex-wrap:wrap;gap:10px;margin-bottom:20px}
.tile{flex:1;min-width:120px;background:var(--card);border:1px solid var(--line);border-top:3px solid var(--tc);border-radius:11px;padding:12px 14px;cursor:pointer;transition:.15s;user-select:none}
.tile:hover{transform:translateY(-2px);box-shadow:0 4px 14px rgba(0,0,0,.08)}
.tile.off{opacity:.35}
.tile .n{font-size:26px;font-weight:800;line-height:1}
.tile .l{font-size:12px;color:var(--muted);margin-top:3px}
.card{background:var(--card);border:1px solid var(--line);border-left:5px solid var(--cc);border-radius:12px;padding:15px 18px;margin:12px 0;box-shadow:0 1px 3px rgba(0,0,0,.05)}
.card h3{margin:0 0 4px;font-size:15px;font-weight:650;display:flex;gap:8px;align-items:flex-start;flex-wrap:wrap}
.pill{font-size:11px;font-weight:700;padding:2px 10px;border-radius:20px;white-space:nowrap}
.pill.cat{color:#fff}
.pill.nh{background:#fde68a;color:#8a5a00}
.inc{font-family:ui-monospace,Consolas,monospace;font-size:12px;color:var(--muted)}
.conf{display:flex;align-items:center;gap:8px;font-size:12px;color:var(--muted);margin:9px 0}
.bar{flex:0 0 150px;height:6px;border-radius:3px;background:var(--line);overflow:hidden}
.bar>i{display:block;height:100%}
.tests{display:flex;flex-wrap:wrap;gap:6px;margin:9px 0}
.tests span{font-family:ui-monospace,Consolas,monospace;font-size:12px;background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:2px 8px}
.ev{background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:8px 11px;font-size:13px;margin-top:8px}
.act{font-size:14px;margin-top:9px}
.ev b,.act b{color:var(--accent)}
"""

_HTML_SCRIPT = (
    "<script>document.querySelectorAll('.tile').forEach(t=>t.onclick=()=>{"
    "t.classList.toggle('off');var c=t.dataset.cat;"
    "document.querySelectorAll('.card[data-cat=\"'+c+'\"]').forEach("
    "el=>el.style.display=t.classList.contains('off')?'none':'')})</script>"
)


def write_triage_html(groups: dict, total_failed: int, out: Path, meta: dict | None = None) -> None:
    """Триаж как самодостаточная HTML-страница: стат-плитки, фильтр, тёмная тема."""
    esc = html.escape
    per_cat = {c: 0 for c in CATEGORY_ORDER}
    for g in groups.values():
        per_cat[g["verdict"].category.value] += 1

    meta_line = ""
    if meta:
        meta_line = (f" · модель {esc(str(meta.get('model')))} · из кэша: "
                     f"{meta.get('cached', 0)}")
    tiles = "".join(
        f'<div class="tile" data-cat="{c}" style="--tc:{_HTML_COLORS[c]}">'
        f'<div class="n" style="color:{_HTML_COLORS[c]}">{per_cat[c]}</div>'
        f'<div class="l">{esc(c)}</div></div>'
        for c in CATEGORY_ORDER
        if per_cat[c]
    )

    cards: list[str] = []
    for category in CATEGORY_ORDER:
        for incident, g in [
            (i, g) for i, g in groups.items() if g["verdict"].category.value == category
        ]:
            v = g["verdict"]
            color = _HTML_COLORS[category]
            cbar = (
                "#16a34a"
                if v.confidence >= 0.8
                else "#e0a800"
                if v.confidence >= 0.6
                else "#dc2626"
            )
            nh = '<span class="pill nh">нужен человек</span>' if v.needs_human else ""
            tests = "".join(
                f'<span title="{esc(t)}">{esc(short(t))}</span>' for t in g["tests"]
            )
            cards.append(
                f'<div class="card" data-cat="{category}" style="--cc:{color}">'
                f'<h3><span class="pill cat" style="background:{color}">{esc(category)}</span>'
                f'<span class="inc">{incident}</span>'
                f"<span>{esc(v.root_cause)}</span>{nh}</h3>"
                f'<div class="conf">уверенность {v.confidence:.2f}'
                f'<span class="bar"><i style="width:{int(v.confidence * 100)}%;'
                f'background:{cbar}"></i></span>· тестов: {len(g["tests"])}</div>'
                f'<div class="tests">{tests}</div>'
                f'<div class="ev"><b>Улики:</b> {esc(v.evidence)}</div>'
                f'<div class="act"><b>Действие:</b> {esc(v.suggested_action)}</div>'
                f"</div>"
            )

    page = (
        '<!doctype html><html lang="ru"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>Триаж прогона</title><style>{_HTML_STYLE}</style></head><body>"
        f'<header><h1>Триаж прогона</h1><div class="sub">Красных тестов: '
        f"{total_failed} · причин после группировки: {len(groups)}{meta_line} · "
        f"клик по плитке - фильтр по категории</div></header>"
        f'<main><div class="tiles">{tiles}</div>{"".join(cards)}</main>'
        f"{_HTML_SCRIPT}</body></html>"
    )
    out.write_text(page, encoding="utf-8")


def build_issues(groups: dict) -> list[dict]:
    """Черновики багов: по одному на инцидент, только уверенные и не спорные."""
    issues = []
    for incident, g in groups.items():
        v = g["verdict"]
        if v.needs_human or v.confidence < ISSUE_CONFIDENCE:
            continue  # спорное - человеку, не в трекер
        issues.append({
            "title": v.draft_bug_title or f"[{v.category.value}] {v.root_cause[:100]}",
            "category": v.category.value,
            "incident": incident,
            "tests": g["tests"],
            "body": (
                f"Затронутые тесты: {', '.join(g['tests'])}\n\n"
                f"Первопричина: {v.root_cause}\n\nУлики: {v.evidence}\n\n"
                f"Рекомендация: {v.suggested_action}"
            ),
            "labels": ["ai-triage", v.category.value],
            "status": "draft",
        })
    return issues


def serenity_issue(issue: dict) -> dict:
    """Черновик в формате тренажёра Serenity: POST /trainer/api/issues."""
    return {
        "title": issue["title"][:200],
        "description": issue["body"],
        "labels": issue["labels"],
        "status": "draft",
        "source": "ai-triage",
        "test": issue["tests"][0] if issue.get("tests") else None,
        "incident": issue.get("incident"),
    }


def file_issues(issues: list[dict], config: Config) -> list[str]:
    """Завести черновики в трекер. Ошибка одного не блокирует остальные."""
    log: list[str] = []
    if config.tracker == "none":
        return ["TRACKER=none: черновики только в issues.json "
                "(задайте TRACKER=serenity|http|jira в .env)"]
    for issue in issues:
        try:
            if config.tracker == "jira":
                if not (config.jira_url and config.jira_project):
                    return ["TRACKER=jira: задайте JIRA_URL и JIRA_PROJECT"]
                resp = requests.post(
                    f"{config.jira_url}/rest/api/2/issue",
                    json={"fields": {
                        "project": {"key": config.jira_project},
                        "summary": issue["title"][:250],
                        "description": issue["body"],
                        "issuetype": {"name": "Bug"},
                        "labels": [label.replace(" ", "_") for label in issue["labels"]],
                    }},
                    auth=(config.jira_user, config.jira_token) if config.jira_user else None,
                    timeout=15,
                )
                target = config.jira_url
            elif config.tracker == "serenity":
                if not config.trainer_token:
                    return ["TRACKER=serenity: задайте TRAINER_TOKEN (токен тренажёра, "
                            "POST /trainer/token)"]
                resp = requests.post(
                    config.issues_url,
                    json=serenity_issue(issue),
                    headers={"X-Trainer-Token": config.trainer_token},
                    timeout=15,
                )
                target = config.issues_url
            else:
                if not config.issues_url:
                    return ["TRACKER=http: задайте ISSUES_URL"]
                resp = requests.post(config.issues_url, json=issue, timeout=15)
                target = config.issues_url
        except requests.RequestException as err:
            log.append(f"!! {issue['title'][:60]}: сеть недоступна ({err})")
            continue
        mark = "->" if resp.status_code < 400 else "!!"
        log.append(f"{mark} {target}: {resp.status_code} {issue['title'][:60]}")
    return log
