"""HTTP client for the Serenity API that validates every product response against the OpenAPI spec."""

from __future__ import annotations

import copy
import os
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any

import requests
import yaml
from openapi_core import OpenAPI
from openapi_core.contrib.requests import RequestsOpenAPIRequest, RequestsOpenAPIResponse

BASE_URL = os.environ.get("SERENITY_BASE_URL", "http://localhost:8081").rstrip("/")
SPEC_PATH = Path(
    os.environ.get("OPENAPI_PATH", Path(__file__).resolve().parents[2] / "product-docs" / "openapi.yaml")
)
SEED_PASSWORD = "Garden2026"


@lru_cache(maxsize=4)
def openapi_for(base_url: str) -> OpenAPI:
    spec = yaml.safe_load(SPEC_PATH.read_text(encoding="utf-8"))
    spec = copy.deepcopy(spec)
    spec["servers"] = [{"url": base_url}]
    return OpenAPI.from_dict(spec)


class ContractError(AssertionError):
    pass


class Api:
    """Product API client. Each response is validated against the spec unless validate=False."""

    def __init__(self, base_url: str = BASE_URL, *, token: str | None = None, session_id: str | None = None,
                 lang: str | None = None) -> None:
        self.base_url = base_url
        self.http = requests.Session()
        self.token = token
        self.session_id = session_id
        self.lang = lang
        self.validated = 0

    # identity helpers
    def guest(self) -> "Api":
        self.session_id = "s-" + uuid.uuid4().hex
        return self

    def login(self, email: str, password: str = SEED_PASSWORD, **kw: Any) -> requests.Response:
        r = self.post("/auth/login", json={"email": email, "password": password}, **kw)
        if r.status_code == 200:
            self.token = r.json()["access_token"]
        return r

    def request(self, method: str, path: str, *, validate: bool = True, headers: dict | None = None,
                **kw: Any) -> requests.Response:
        h: dict[str, str] = {}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        if self.session_id:
            h["X-Session-Id"] = self.session_id
        if self.lang:
            h["Accept-Language"] = self.lang
        h.update(headers or {})
        resp = self.http.request(method, self.base_url + path, headers=h, timeout=30, **kw)
        if validate:
            self.check(resp)
        return resp

    def check(self, resp: requests.Response) -> None:
        try:
            openapi_for(self.base_url).validate_response(
                RequestsOpenAPIRequest(resp.request), RequestsOpenAPIResponse(resp)
            )
        except Exception as exc:  # noqa: BLE001 - re-raised as a test failure with context
            raise ContractError(
                f"{resp.request.method} {resp.request.url} -> {resp.status_code}: response violates OpenAPI: "
                f"{exc!r}\nbody: {resp.text[:800]}"
            ) from exc
        self.validated += 1

    def get(self, path: str, **kw: Any) -> requests.Response:
        return self.request("GET", path, **kw)

    def post(self, path: str, **kw: Any) -> requests.Response:
        return self.request("POST", path, **kw)

    def patch(self, path: str, **kw: Any) -> requests.Response:
        return self.request("PATCH", path, **kw)

    def delete(self, path: str, **kw: Any) -> requests.Response:
        return self.request("DELETE", path, **kw)


class Hooks:
    """Trainer test API (/trainer/test-api), not part of the product contract."""

    def __init__(self, base_url: str = BASE_URL) -> None:
        self.base = base_url + "/trainer/test-api"
        self.http = requests.Session()

    def _ok(self, r: requests.Response) -> Any:
        assert r.status_code == 200, f"test hook failed: {r.status_code} {r.text}"
        return r.json()

    def reset(self) -> None:
        self._ok(self.http.post(self.base + "/reset", timeout=30))

    def advance(self, **delta: int) -> Any:
        return self._ok(self.http.post(self.base + "/clock/advance", json=delta, timeout=10))

    def move(self, order_id: str, status: str) -> Any:
        return self._ok(self.http.post(f"{self.base}/orders/{order_id}/status", json={"status": status}, timeout=10))

    def outbox(self, **params: str) -> list[dict]:
        return self._ok(self.http.get(self.base + "/outbox", params=params, timeout=10))

    def gateway_timeout(self, count: int = 1) -> Any:
        return self._ok(self.http.post(self.base + "/gateway/timeout", json={"count": count}, timeout=10))


def err_code(resp: requests.Response) -> str:
    return resp.json()["error"]["code"]
