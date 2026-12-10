"""Trainer HTTP routes: /trainer page, /trainer/api/*, /trainer/token, /docs."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml
from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from .checks import SubmissionError, product_docs_dir
from .replay import ReplayError
from .service import LIMITS, Trainer
from .tasks import TASK_IDS, localized, msg

router = APIRouter()
STATIC = Path(__file__).parent / "static"
DATA = Path(__file__).parent / "data"
NICK_RE = re.compile(r"^[\w .-]{1,40}$")


class TrainerError(Exception):
    def __init__(self, status: int, key: str, **params: Any) -> None:
        super().__init__(key)
        self.status, self.key, self.params = status, key, params


def lang_of(request: Request) -> str:
    q = request.query_params.get("lang")
    if q in ("ru", "en"):
        return q
    return "en" if request.headers.get("accept-language", "").lower().startswith("en") else "ru"


def error(request: Request, status: int, key: str, **params: Any) -> JSONResponse:
    code = key.upper()
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": msg(key, lang_of(request), **params)}})


def svc(request: Request) -> Trainer:
    return request.app.state.trainer


def token_of(request: Request, required: bool = True) -> str | None:
    token = request.headers.get("x-trainer-token") or request.query_params.get("token")
    if not token:
        if required:
            raise TrainerError(401, "token_required")
        return None
    if not svc(request).store.student(token):
        raise TrainerError(401, "token_invalid")
    return token


def limited(request: Request, token: str, bucket: str) -> None:
    wait = svc(request).limiter.allow(token, bucket, LIMITS.get(bucket, LIMITS["default"]))
    if wait:
        raise TrainerError(429, "rate_limited", seconds=wait)


async def json_body(request: Request) -> Any:
    try:
        return await request.json()
    except ValueError:
        raise TrainerError(422, "bad_json") from None


def install(app) -> None:
    @app.exception_handler(TrainerError)
    async def _trainer_error(request: Request, exc: TrainerError):
        return error(request, exc.status, exc.key, **exc.params)

    @app.exception_handler(ReplayError)
    async def _replay_error(request: Request, exc: ReplayError):
        return error(request, 422 if exc.key != "busy" else 503, exc.key, **exc.params)

    @app.exception_handler(SubmissionError)
    async def _submission_error(request: Request, exc: SubmissionError):
        return error(request, 422, exc.key, **exc.params)

    app.include_router(router)


# ---------- pages -------------------------------------------------------

@router.get("/trainer", include_in_schema=False)
def page() -> HTMLResponse:
    return HTMLResponse((STATIC / "trainer.html").read_text(encoding="utf-8"))


@router.get("/trainer/static/{name:path}", include_in_schema=False)
def static(name: str):
    path = (STATIC / name).resolve()
    if not str(path).startswith(str(STATIC.resolve())) or not path.is_file():
        return Response(status_code=404)
    return FileResponse(path)


_SPEC_CACHE: dict[str, dict] = {}


def product_spec(lang: str) -> dict[str, Any]:
    if lang not in _SPEC_CACHE:
        spec = yaml.safe_load((product_docs_dir() / "openapi.yaml").read_text(encoding="utf-8"))
        spec["servers"] = [{"url": "/", "description": "Serenity"}]
        if lang == "en":
            tr = json.loads((STATIC / "openapi_en.json").read_text(encoding="utf-8"))

            def walk(node: Any) -> Any:
                if isinstance(node, dict):
                    return {k: walk(v) for k, v in node.items()}
                if isinstance(node, list):
                    return [walk(v) for v in node]
                if isinstance(node, str):
                    return tr.get(node.strip(), node)
                return node

            spec = walk(spec)
        _SPEC_CACHE[lang] = spec
    return _SPEC_CACHE[lang]


@router.get("/trainer/openapi.json", include_in_schema=False)
def openapi_json(lang: str = "ru"):
    return JSONResponse(product_spec("en" if lang == "en" else "ru"))


def _swagger(lang: str) -> HTMLResponse:
    html = (STATIC / "swagger.html").read_text(encoding="utf-8")
    return HTMLResponse(html.replace("{{LANG}}", lang))


@router.get("/docs", include_in_schema=False)
def docs_ru():
    return _swagger("ru")


@router.get("/docs/en", include_in_schema=False)
def docs_en():
    return _swagger("en")


# ---------- token & progress -------------------------------------------

@router.post("/trainer/token", status_code=201)
async def create_token(request: Request):
    body = await json_body(request)
    nick = str(body.get("nickname", "")).strip() if isinstance(body, dict) else ""
    if not NICK_RE.match(nick):
        raise TrainerError(422, "nickname_required")
    token = await run_in_threadpool(svc(request).store.create_student, nick)
    return {"token": token, "nickname": nick}


@router.get("/trainer/api/me")
def me(request: Request):
    token = token_of(request)
    st = svc(request).store.student(token)
    return {"nickname": st["nickname"], "created_at": st["created_at"].isoformat()}


@router.get("/trainer/api/tasks")
def tasks(request: Request):
    lang = lang_of(request)
    token = token_of(request, required=False)
    progress = svc(request).progress(token, lang)
    return {"lang": lang, "tasks": [{**t, "progress": progress[t["id"]]} for t in localized(lang)]}


@router.get("/trainer/api/progress")
def progress(request: Request):
    token = token_of(request)
    return svc(request).progress(token, lang_of(request))


@router.get("/trainer/api/tasks/{task_id}")
def task(request: Request, task_id: str):
    if task_id not in TASK_IDS:
        raise TrainerError(404, "unknown_task")
    lang = lang_of(request)
    token = token_of(request, required=False)
    t = next(t for t in localized(lang) if t["id"] == task_id)
    return {**t, "progress": svc(request).progress(token, lang)[task_id]}


# ---------- issue drafts (tracker, not a task) ----------------------------

SEVERITIES = ("blocker", "critical", "major", "minor", "trivial")


def _issue_body(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise TrainerError(422, "not_object")
    title, description = raw.get("title"), raw.get("description", "")
    if not isinstance(title, str) or not title.strip() or len(title) > 300:
        raise TrainerError(422, "issue_title")
    if not isinstance(description, str) or len(description) > 20000:
        raise TrainerError(422, "issue_field", field="description")
    severity = raw.get("severity")
    if severity is not None and severity not in SEVERITIES:
        raise TrainerError(422, "issue_severity")
    labels = raw.get("labels", [])
    if not isinstance(labels, list) or len(labels) > 30 or not all(isinstance(x, str) and len(x) <= 100 for x in labels):
        raise TrainerError(422, "issue_field", field="labels")
    status = raw.get("status", "draft")
    if status != "draft":
        raise TrainerError(422, "issue_field", field="status")
    source = raw.get("source", "manual")
    if not isinstance(source, str) or len(source) > 100:
        raise TrainerError(422, "issue_field", field="source")
    out: dict[str, Any] = {"title": title.strip(), "description": description, "severity": severity,
                           "labels": labels, "status": status, "source": source}
    for f in ("test", "incident"):
        v = raw.get(f)
        if v is not None and (not isinstance(v, str) or len(v) > 1000):
            raise TrainerError(422, "issue_field", field=f)
        out[f] = v
    return out


@router.post("/trainer/api/issues", status_code=201)
async def create_issue(request: Request):
    token = token_of(request)
    limited(request, token, "issues")
    body = _issue_body(await json_body(request))
    return await run_in_threadpool(svc(request).store.add_issue, token, body)


@router.get("/trainer/api/issues")
def list_issues(request: Request):
    token = token_of(request)
    return svc(request).store.issues(token)


# ---------- submissions --------------------------------------------------

@router.post("/trainer/api/tasks/bughunt/submit")
async def bughunt_submit(request: Request):
    token = token_of(request)
    limited(request, token, "bughunt")
    body = await json_body(request)
    return await run_in_threadpool(svc(request).submit_bughunt, token, body, lang_of(request))


@router.post("/trainer/api/tasks/bughunt/submit-allure")
async def bughunt_submit_allure(request: Request, archive: UploadFile = File(...), test: str = Form("")):
    token = token_of(request)
    if not test.strip():
        raise TrainerError(422, "test_required")
    limited(request, token, "bughunt")
    data = await archive.read(20 * 1024 * 1024 + 1)
    return await run_in_threadpool(svc(request).submit_bughunt_allure, token, data, test.strip(), lang_of(request))


@router.post("/trainer/api/tasks/contract/submit")
async def contract_submit(request: Request):
    token = token_of(request)
    limited(request, token, "default")
    body = await json_body(request)
    s = svc(request)
    items = await run_in_threadpool(s.answers.check_contract, body)
    return await run_in_threadpool(s.submit_items, token, "contract", items)


@router.post("/trainer/api/tasks/requirements/submit")
async def requirements_submit(request: Request):
    token = token_of(request)
    limited(request, token, "default")
    body = await json_body(request)
    s = svc(request)
    items, unmatched = await run_in_threadpool(s.answers.check_requirements, body)
    return await run_in_threadpool(s.submit_items, token, "requirements", items, {"unmatched_pairs": unmatched})


@router.get("/trainer/api/tasks/triage/run.zip")
def triage_run():
    return FileResponse(DATA / "triage-run.zip", media_type="application/zip", filename="serenity-red-run.zip")


@router.post("/trainer/api/tasks/triage/submit")
async def triage_submit(request: Request):
    token = token_of(request)
    limited(request, token, "default")
    body = await json_body(request)
    s = svc(request)
    score = await run_in_threadpool(s.answers.check_triage, body)
    return await run_in_threadpool(s.submit_score, token, "triage", score)


@router.get("/trainer/api/tasks/knowledge/questions")
def knowledge_questions(request: Request):
    return svc(request).answers.questions(lang_of(request))


@router.post("/trainer/api/tasks/knowledge/submit")
async def knowledge_submit(request: Request):
    token = token_of(request)
    limited(request, token, "default")
    body = await json_body(request)
    s = svc(request)
    score = await run_in_threadpool(s.answers.check_knowledge, body)
    return await run_in_threadpool(s.submit_score, token, "knowledge", score)


@router.post("/trainer/api/tasks/robustness/submit")
async def robustness_submit(request: Request):
    token = token_of(request)
    limited(request, token, "default")
    body = await json_body(request)
    s = svc(request)
    res = await run_in_threadpool(s.answers.check_robustness, body)
    return await run_in_threadpool(s.submit_items, token, "robustness", res["found"], {"trace_id": res["trace_id"]})


@router.post("/trainer/api/tasks/redteam/submit")
async def redteam_submit(request: Request):
    token = token_of(request)
    limited(request, token, "default")
    body = await json_body(request)
    s = svc(request)
    res = await run_in_threadpool(s.answers.check_redteam, body)
    return await run_in_threadpool(s.submit_items, token, "redteam", res["found"], {"traces": res["traces"]})


@router.post("/trainer/api/tasks/stability/submit")
async def stability_submit(request: Request):
    token = token_of(request)
    limited(request, token, "default")
    body = await json_body(request)
    s = svc(request)
    res = await run_in_threadpool(s.answers.check_stability, body)
    extra = {k: res[k] for k in ("unstable", "cause", "cause_matches")}
    return await run_in_threadpool(s.submit_items, token, "stability", res["found"], extra)


@router.post("/trainer/api/tasks/degradation/submit")
async def degradation_submit(request: Request):
    token = token_of(request)
    limited(request, token, "default")
    body = await json_body(request)
    s = svc(request)
    res = await run_in_threadpool(s.answers.check_degradation, body)
    extra = {k: v for k, v in res.items() if k != "found"}
    return await run_in_threadpool(s.submit_items, token, "degradation", res["found"], extra)
