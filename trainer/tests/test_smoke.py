"""Smoke checks of the shop: the service is up and the main flow works."""

from __future__ import annotations

import os
import re
import uuid

import pytest
import requests

BASE_URL = os.environ.get("SERENITY_BASE_URL", "http://localhost:8080").rstrip("/")


@pytest.fixture(autouse=True)
def fresh_shop():
    requests.post(BASE_URL + "/trainer/test-api/reset", timeout=30).raise_for_status()


def guest() -> requests.Session:
    s = requests.Session()
    s.headers["X-Session-Id"] = "smoke-" + uuid.uuid4().hex
    return s


def test_health():
    assert requests.get(BASE_URL + "/health", timeout=10).json() == {"status": "ok"}


def test_catalog_lists_products():
    r = requests.get(BASE_URL + "/catalog/products", timeout=10)
    assert r.status_code == 200 and len(r.json()) == 20
    assert requests.get(BASE_URL + "/catalog/products/SR-1004", timeout=10).json()["title"]


def test_register_and_login():
    r = requests.post(BASE_URL + "/auth/register",
                      json={"email": "smoke@example.com", "password": "Sunflower42"}, timeout=10)
    assert r.status_code == 201 and r.json()["status"] == "pending_confirmation"
    r = requests.post(BASE_URL + "/auth/login",
                      json={"email": "anna@serenity.test", "password": "Garden2026"}, timeout=10)
    assert r.status_code == 200 and r.json()["access_token"]


def test_cart_and_guest_order():
    s = guest()
    r = s.post(BASE_URL + "/cart/items", json={"product_id": "SR-1004", "quantity": 1}, timeout=10)
    assert r.status_code == 200 and r.json()["total"] == 1500
    r = s.post(BASE_URL + "/orders", json={
        "delivery_option": "standard", "delivery_address": "Тула, ул. Садовая, 5",
        "email": "smoke@example.com", "name": "Smoke"}, timeout=30)
    assert r.status_code == 201
    order = r.json()
    assert order["status"] == "new" and order["total"] == 1799
    assert s.get(f"{BASE_URL}/orders/{order['id']}", timeout=10).json()["id"] == order["id"]


def trainer_enabled() -> bool:
    return requests.get(BASE_URL + "/trainer/api/tasks", timeout=10).status_code == 200


def test_trainer_tasks_and_docs():
    if not trainer_enabled():
        pytest.skip("trainer is disabled on this instance (TRAINER=0)")
    for lang in ("ru", "en"):
        tasks = requests.get(BASE_URL + "/trainer/api/tasks", params={"lang": lang}, timeout=10).json()["tasks"]
        assert [t["id"] for t in tasks] == ["bughunt", "contract", "requirements", "triage", "knowledge", "robustness",
                                              "redteam", "stability", "degradation"]
    assert requests.get(BASE_URL + "/trainer", timeout=10).status_code == 200
    assert requests.get(BASE_URL + "/docs", timeout=10).status_code == 200
    spec_en = requests.get(BASE_URL + "/trainer/openapi.json", params={"lang": "en"}, timeout=10).text
    assert not re.search("[а-яА-Я]", spec_en), "untranslated text in /docs/en"
    assert requests.get(BASE_URL + "/trainer/api/tasks/knowledge/questions", timeout=10).status_code == 200
