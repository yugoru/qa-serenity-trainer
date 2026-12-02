"""Replay of a reproduction on two isolated shop instances.

The same request sequence runs on a fresh instance with profile "on" and on a
fresh instance with profile "off" (separate schemas, reset before every run).
A case counts when its trace key appeared on "on" during a step whose
normalized response differs between the two instances.
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from starlette.testclient import TestClient

from ..core import Shop

MAX_STEPS = 60
TIME_BUDGET_S = 60.0
ALLOWED_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}
PASS_HEADERS = {"authorization", "x-session-id", "accept-language", "content-type"}
FORBIDDEN_PREFIXES = ("/trainer/internal", "/trainer/api", "/trainer/token", "/docs", "/static")
VOLATILE_KEYS = {"access_token", "created_at", "published_at", "delivered_at", "now", "at"}
MAP_KEYS = {"access_token", "id", "order_id"}
_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
_TOKEN_IN_TEXT_RE = re.compile(r"token=[\w-]+")
_VAR_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
_PATH_RE = re.compile(r"\.?([A-Za-z_][A-Za-z0-9_]*)|\[(\d+)\]")


class ReplayError(Exception):
    def __init__(self, key: str, **params: Any) -> None:
        super().__init__(key)
        self.key = key
        self.params = params


@dataclass
class Step:
    method: str
    path: str
    headers: dict[str, str] = field(default_factory=dict)
    json: Any = None
    params: dict[str, Any] | None = None
    save: dict[str, str] = field(default_factory=dict)
    parallel: bool = False
    recorded: Any = None  # recorded response body (allure import), used to map ids


def parse_steps(data: Any) -> list[Step]:
    if not isinstance(data, dict) or not isinstance(data.get("steps"), list):
        raise ReplayError("steps_missing")
    raw = data["steps"]
    if not raw:
        raise ReplayError("steps_missing")
    if len(raw) > MAX_STEPS:
        raise ReplayError("too_many_steps", limit=MAX_STEPS)
    steps = []
    for i, s in enumerate(raw, 1):
        if not isinstance(s, dict):
            raise ReplayError("bad_step", n=i)
        method = str(s.get("method", "")).upper()
        path = s.get("path")
        if method not in ALLOWED_METHODS or not isinstance(path, str) or not path.startswith("/"):
            raise ReplayError("bad_step", n=i)
        if path.startswith(FORBIDDEN_PREFIXES):
            raise ReplayError("forbidden_path", n=i)
        headers = s.get("headers") or {}
        save = s.get("save") or {}
        params = s.get("params")
        if not isinstance(headers, dict) or not isinstance(save, dict) or (params is not None and not isinstance(params, dict)):
            raise ReplayError("bad_step", n=i)
        steps.append(Step(
            method=method, path=path,
            headers={str(k): str(v) for k, v in headers.items()},
            json=s.get("json"), params=params,
            save={str(k): str(v) for k, v in save.items()},
            parallel=bool(s.get("parallel", False)),
            recorded=s.get("_recorded"),
        ))
    return steps


# ---------- helpers ---------------------------------------------------------

def _subst(value: Any, env: dict[str, str]) -> Any:
    if isinstance(value, str):
        if env:
            return _VAR_RE.sub(lambda m: env.get(m.group(1), m.group(0)), value)
        return value
    if isinstance(value, list):
        return [_subst(v, env) for v in value]
    if isinstance(value, dict):
        return {k: _subst(v, env) for k, v in value.items()}
    return value


def _remap(value: Any, idmap: dict[str, str]) -> Any:
    if not idmap:
        return value
    if isinstance(value, str):
        return idmap.get(value, value)
    if isinstance(value, list):
        return [_remap(v, idmap) for v in value]
    if isinstance(value, dict):
        return {k: _remap(v, idmap) for k, v in value.items()}
    return value


def _remap_path(path: str, idmap: dict[str, str]) -> str:
    if not idmap:
        return path
    base, sep, query = path.partition("?")
    base = "/".join(idmap.get(seg, seg) for seg in base.split("/"))
    return base + sep + query


def _remap_headers(headers: dict[str, str], idmap: dict[str, str]) -> dict[str, str]:
    out = {}
    for k, v in headers.items():
        if k.lower() == "authorization" and v.lower().startswith("bearer "):
            tok = v[7:].strip()
            v = "Bearer " + idmap.get(tok, tok)
        out[k] = v
    return out


def json_path(doc: Any, path: str) -> Any:
    p = path.strip()
    if p.startswith("$"):
        p = p[1:]
    cur = doc
    for m in _PATH_RE.finditer(p):
        key, idx = m.group(1), m.group(2)
        try:
            cur = cur[key] if key is not None else cur[int(idx)]
        except (KeyError, IndexError, TypeError):
            return None
    return cur


def _collect_ids(recorded: Any, actual: Any, out: dict[str, str]) -> None:
    if isinstance(recorded, dict) and isinstance(actual, dict):
        for k, v in recorded.items():
            if k not in actual:
                continue
            a = actual[k]
            if k in MAP_KEYS and isinstance(v, (str, int)) and isinstance(a, (str, int)) and str(v) != str(a):
                out[str(v)] = str(a)
            else:
                _collect_ids(v, a, out)
    elif isinstance(recorded, list) and isinstance(actual, list):
        for v, a in zip(recorded, actual):
            _collect_ids(v, a, out)


def normalize(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: ("*" if k in VOLATILE_KEYS else normalize(v)) for k, v in sorted(value.items())}
    if isinstance(value, list):
        return [normalize(v) for v in value]
    if isinstance(value, str):
        if _ISO_RE.match(value):
            return "<ts>"
        return _TOKEN_IN_TEXT_RE.sub("token=*", value)
    return value


@dataclass
class Outcome:
    status: int
    body: Any
    keys: set[str]


class Replayer:
    def __init__(self, on: tuple[Shop, Any], off: tuple[Shop, Any]) -> None:
        self.on_shop, self.on_app = on
        self.off_shop, self.off_app = off
        self.lock = threading.Lock()

    # one request ---------------------------------------------------------
    def _send(self, client: TestClient, step: Step, env: dict[str, str], idmap: dict[str, str]):
        path = _remap_path(_subst(step.path, env), idmap)
        headers = {k: v for k, v in _subst(step.headers, env).items() if k.lower() in PASS_HEADERS}
        headers = _remap_headers(headers, idmap)
        body = _remap(_subst(step.json, env), idmap)
        params = _subst(step.params, env) if step.params else None
        kwargs: dict[str, Any] = {"headers": headers, "params": params}
        if body is not None:
            kwargs["json"] = body
        resp = client.request(step.method, path, **kwargs)
        try:
            data = resp.json()
        except ValueError:
            data = {"_text": resp.text[:2000]}
        return resp.status_code, data

    # one instance --------------------------------------------------------
    def _play(self, shop: Shop, app: Any, steps: list[Step]) -> list[Outcome]:
        groups: list[list[Step]] = []
        for st in steps:
            if st.parallel and groups and groups[-1][-1].parallel:
                groups[-1].append(st)
            else:
                groups.append([st])
        started = time.monotonic()
        outcomes: list[Outcome] = []
        env: dict[str, str] = {}
        idmap: dict[str, str] = {}
        with TestClient(app, base_url="http://serenity.local", raise_server_exceptions=False) as client:
            r = client.post("/trainer/test-api/reset")
            if r.status_code != 200:
                raise ReplayError("instance_unavailable")
            last = 0
            for group in groups:
                if time.monotonic() - started > TIME_BUDGET_S:
                    raise ReplayError("time_budget", seconds=int(TIME_BUDGET_S))
                if len(group) == 1:
                    results = [self._send(client, group[0], env, idmap)]
                else:
                    results = [None] * len(group)
                    barrier = threading.Barrier(len(group))

                    def run(i: int, st: Step) -> None:
                        try:
                            barrier.wait(timeout=10)
                        except threading.BrokenBarrierError:
                            pass
                        results[i] = self._send(client, st, env, idmap)

                    threads = [threading.Thread(target=run, args=(i, st)) for i, st in enumerate(group)]
                    for t in threads:
                        t.start()
                    for t in threads:
                        t.join(timeout=TIME_BUDGET_S)
                    if any(r is None for r in results):
                        raise ReplayError("time_budget", seconds=int(TIME_BUDGET_S))
                events = shop.trace.read(last)
                if events:
                    last = events[-1]["id"]
                keys = {e["key"] for e in events}
                for st, (status, data) in zip(group, results):
                    for var, jp in st.save.items():
                        val = json_path(data, jp)
                        if val is not None:
                            env[var] = val if isinstance(val, str) else json.dumps(val) if isinstance(val, (dict, list)) else str(val)
                    if st.recorded is not None:
                        _collect_ids(st.recorded, data, idmap)
                if len(group) == 1:
                    status, data = results[0]
                    outcomes.append(Outcome(status, normalize(data), keys))
                else:
                    merged = sorted(json.dumps([s, normalize(d)], sort_keys=True, ensure_ascii=False) for s, d in results)
                    outcomes.append(Outcome(0, merged, keys))
        return outcomes

    # both instances ------------------------------------------------------
    def run(self, steps: list[Step]) -> dict[str, Any]:
        if not self.lock.acquire(timeout=TIME_BUDGET_S * 2):
            raise ReplayError("busy")
        try:
            on = self._play(self.on_shop, self.on_app, steps)
            off = self._play(self.off_shop, self.off_app, steps)
        finally:
            self.lock.release()
        found: set[str] = set()
        differing = 0
        for a, b in zip(on, off):
            if a.status != b.status or a.body != b.body:
                differing += 1
                found |= a.keys
        statuses = []
        for o in on:
            statuses.append(o.status if o.status else "parallel")
        return {"found": sorted(found), "steps": len(steps), "statuses": statuses, "differing_steps": differing}
