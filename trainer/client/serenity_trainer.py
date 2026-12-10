#!/usr/bin/env python3
"""Serenity trainer CLI.

    python serenity_trainer.py token <nickname>          get a token and remember it
    python serenity_trainer.py tasks                     list tasks with status
    python serenity_trainer.py progress                  progress as JSON
    python serenity_trainer.py submit <task> <file>      submit a JSON file
    python serenity_trainer.py submit bughunt <zip> --test <fullName>   submit allure-results
    python serenity_trainer.py questions [--out questions.json]        knowledge questions
    python serenity_trainer.py run [--out run.zip]       download the red run for the triage task

Settings: --url or SERENITY_TRAINER_URL (default http://localhost:8080),
token: SERENITY_TRAINER_TOKEN or ~/.serenity-trainer.json (written by "token").
Requires only Python 3.10+ and httpx.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import httpx

CONFIG = Path.home() / ".serenity-trainer.json"
TASKS = ("bughunt", "contract", "requirements", "triage", "knowledge", "robustness", "redteam", "stability",
         "degradation")


def load_config() -> dict:
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def fail(resp: httpx.Response) -> None:
    try:
        err = resp.json()["error"]
        msg = f"{err['code']}: {err['message']}"
    except (ValueError, KeyError, TypeError):
        msg = resp.text[:500]
    sys.exit(f"error {resp.status_code}: {msg}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Serenity trainer client")
    ap.add_argument("--url", default=os.environ.get("SERENITY_TRAINER_URL") or load_config().get("url")
                    or "http://localhost:8080")
    ap.add_argument("--lang", choices=["ru", "en"], default=os.environ.get("SERENITY_TRAINER_LANG", "ru"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("token")
    p.add_argument("nickname")
    sub.add_parser("tasks")
    sub.add_parser("progress")
    p = sub.add_parser("submit")
    p.add_argument("task", choices=TASKS)
    p.add_argument("file")
    p.add_argument("--test", help="test fullName for an allure-results zip (bughunt)")
    p = sub.add_parser("questions")
    p.add_argument("--out")
    p = sub.add_parser("run")
    p.add_argument("--out", default="serenity-red-run.zip")
    args = ap.parse_args()

    base = args.url.rstrip("/")
    token = os.environ.get("SERENITY_TRAINER_TOKEN") or load_config().get("token")
    headers = {"Accept-Language": args.lang}
    if token:
        headers["X-Trainer-Token"] = token
    client = httpx.Client(base_url=base, headers=headers, timeout=180)

    if args.cmd == "token":
        r = client.post("/trainer/token", json={"nickname": args.nickname})
        if r.status_code != 201:
            fail(r)
        data = r.json()
        CONFIG.write_text(json.dumps({"url": base, "token": data["token"]}), encoding="utf-8")
        print(data["token"])
        print(f"saved to {CONFIG}", file=sys.stderr)
        return 0

    if args.cmd == "tasks":
        r = client.get("/trainer/api/tasks", params={"lang": args.lang})
        if r.status_code != 200:
            fail(r)
        for i, t in enumerate(r.json()["tasks"], 1):
            p = t["progress"]
            extra = f"{p['done']}/{p['total']}" if "total" in p else (json.dumps(p.get("best")) if p.get("best") else "")
            print(f"{i}. {t['id']:<13} {p['status']:<12} {extra}  {t['title']}")
        return 0

    if args.cmd == "progress":
        r = client.get("/trainer/api/progress", params={"lang": args.lang})
        if r.status_code != 200:
            fail(r)
        print(json.dumps(r.json(), ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "questions":
        r = client.get("/trainer/api/tasks/knowledge/questions", params={"lang": args.lang})
        if r.status_code != 200:
            fail(r)
        text = json.dumps(r.json(), ensure_ascii=False, indent=2)
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
            print(f"saved to {args.out}", file=sys.stderr)
        else:
            print(text)
        return 0

    if args.cmd == "run":
        r = client.get("/trainer/api/tasks/triage/run.zip")
        if r.status_code != 200:
            fail(r)
        Path(args.out).write_bytes(r.content)
        print(f"saved to {args.out}")
        return 0

    # submit
    path = Path(args.file)
    if args.task == "bughunt" and path.suffix == ".zip":
        if not args.test:
            sys.exit("--test <fullName> is required for an allure-results archive")
        r = client.post("/trainer/api/tasks/bughunt/submit-allure",
                        files={"archive": (path.name, path.read_bytes(), "application/zip")}, data={"test": args.test})
    else:
        try:
            body = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            sys.exit(f"{path}: not valid JSON: {exc}")
        r = client.post(f"/trainer/api/tasks/{args.task}/submit", json=body)
    if r.status_code != 200:
        fail(r)
    print(json.dumps(r.json(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
