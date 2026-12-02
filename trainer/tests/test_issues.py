"""Bug draft tracker: POST/GET /trainer/api/issues (INTERFACES.md, "Черновики багов")."""

from __future__ import annotations

import os
import re

import pytest
import requests

BASE_URL = os.environ.get("SERENITY_BASE_URL", "http://localhost:8080").rstrip("/")
API = BASE_URL + "/trainer/api/issues"


@pytest.fixture(scope="module", autouse=True)
def trainer_on():
    if requests.get(BASE_URL + "/trainer/api/tasks", timeout=10).status_code != 200:
        pytest.skip("trainer is disabled on this instance (TRAINER=0)")


def new_token(nick: str = "issues") -> str:
    r = requests.post(BASE_URL + "/trainer/token", json={"nickname": nick}, timeout=10)
    assert r.status_code == 201
    return r.json()["token"]


DRAFT = {"title": "Промокод снижает цену товара со скидкой", "description": "Шаги: ...", "severity": "major",
         "labels": ["promo", "triage"], "status": "draft", "source": "ai-triage",
         "test": "polygon.test_polygon_shop#test_promo_mixed_cart", "incident": "inc-1"}


def test_create_and_list_own_drafts():
    tok, other = new_token("a"), new_token("b")
    r = requests.post(API, json=DRAFT, headers={"X-Trainer-Token": tok}, timeout=10)
    assert r.status_code == 201
    body = r.json()
    assert re.fullmatch(r"SRN-\d+", body["id"])
    assert {k: body[k] for k in DRAFT} == DRAFT
    assert body["created_at"]
    minimal = requests.post(API, json={"title": "Второй"}, headers={"X-Trainer-Token": tok}, timeout=10).json()
    assert minimal["status"] == "draft" and minimal["severity"] is None and minimal["labels"] == []
    mine = requests.get(API, headers={"X-Trainer-Token": tok}, timeout=10).json()
    assert [i["id"] for i in mine] == [body["id"], minimal["id"]]
    assert requests.get(API, headers={"X-Trainer-Token": other}, timeout=10).json() == []


def test_token_required():
    assert requests.post(API, json=DRAFT, timeout=10).status_code == 401
    assert requests.get(API, timeout=10).status_code == 401
    assert requests.get(API, headers={"X-Trainer-Token": "st-unknown"}, timeout=10).status_code == 401


@pytest.mark.parametrize("patch", [
    {"title": ""}, {"title": None}, {"severity": "high"}, {"labels": "promo"}, {"status": "open"}, {"test": 5},
])
def test_invalid_drafts_rejected(patch):
    tok = new_token()
    r = requests.post(API, json={**DRAFT, **patch}, headers={"X-Trainer-Token": tok}, timeout=10)
    assert r.status_code == 422 and r.json()["error"]["code"]
