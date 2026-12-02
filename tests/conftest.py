"""Фикстуры и Allure-обвязка для тестов магазина Serenity.

Каждый HTTP-запрос оформляется шагом Allure с двумя вложениями:
"Запрос" - {"method", "url", "headers", "json", "params"},
"Ответ" - {"status", "headers", "json"} или {"status", "headers", "text"}.
По этим вложениям тренажёр восстанавливает воспроизведение (задание "Охота на дефекты").
"""

from __future__ import annotations

import json
import os
import uuid

import allure
import pytest
import requests

BASE_URL = os.getenv("SERENITY_URL", "http://localhost:8080").rstrip("/")
SEED_PASSWORD = "Garden2026"
OWNER = "serenity-qa"


def _attach_json(name: str, payload: dict) -> None:
    allure.attach(
        json.dumps(payload, ensure_ascii=False, indent=2),
        name=name,
        attachment_type=allure.attachment_type.JSON,
    )


def api_request(session: requests.Session, method: str, path: str, *, title: str | None = None,
                **kwargs) -> requests.Response:
    """HTTP-запрос к магазину как шаг Allure с вложениями "Запрос" и "Ответ"."""
    url = BASE_URL + path
    with allure.step(title or f"{method} {path}"):
        headers = {**session.headers, **(kwargs.get("headers") or {})}
        headers.pop("User-Agent", None)
        headers.pop("Accept-Encoding", None)
        headers.pop("Accept", None)
        headers.pop("Connection", None)
        _attach_json("Запрос", {
            "method": method,
            "url": url,
            "headers": dict(headers),
            "json": kwargs.get("json"),
            "params": kwargs.get("params"),
        })
        kwargs.setdefault("timeout", 30)
        resp = session.request(method, url, **kwargs)
        answer: dict = {"status": resp.status_code, "headers": dict(resp.headers)}
        try:
            answer["json"] = resp.json()
        except ValueError:
            answer["text"] = resp.text[:3000]
        _attach_json("Ответ", answer)
        return resp


def check(title: str):
    """Шаг-проверка: with check("Проверить, что ..."): вокруг assert."""
    return allure.step(title)


class Hooks:
    """Тестовые хуки тренажёра /trainer/test-api. Вызовы попадают в отчёт как обычные запросы."""

    def __init__(self) -> None:
        self.session = requests.Session()

    def move(self, order_id: str, status: str) -> requests.Response:
        return api_request(self.session, "POST", f"/trainer/test-api/orders/{order_id}/status",
                           title=f"Перевести заказ в статус {status}", json={"status": status})

    def outbox(self, order_id: str) -> list[dict]:
        resp = api_request(self.session, "GET", "/trainer/test-api/outbox",
                           title="Запросить исходящие уведомления по заказу", params={"order_id": order_id})
        return resp.json()

    def advance(self, **delta: int) -> requests.Response:
        return api_request(self.session, "POST", "/trainer/test-api/clock/advance",
                           title="Сдвинуть часы магазина", json=delta)


@pytest.fixture(autouse=True)
def fresh_shop():
    """Каждый тест начинается с исходных данных магазина."""
    allure.dynamic.label("owner", OWNER)
    resp = requests.post(BASE_URL + "/trainer/test-api/reset", timeout=30)
    assert resp.status_code == 200, f"сброс данных магазина: {resp.status_code} {resp.text[:200]}"


@pytest.fixture
def hooks() -> Hooks:
    return Hooks()


@pytest.fixture
def guest() -> requests.Session:
    """Гость: анонимная сессия X-Session-Id."""
    session = requests.Session()
    session.headers["X-Session-Id"] = "guest-" + uuid.uuid4().hex
    return session


def login(email: str, password: str = SEED_PASSWORD, session: requests.Session | None = None) -> requests.Session:
    session = session or requests.Session()
    resp = api_request(session, "POST", "/auth/login", title=f"Войти как {email}",
                       json={"email": email, "password": password})
    assert resp.status_code == 200, f"вход {email}: {resp.status_code} {resp.text[:200]}"
    session.headers["Authorization"] = "Bearer " + resp.json()["access_token"]
    return session


@pytest.fixture
def anna() -> requests.Session:
    return login("anna@serenity.test")


@pytest.fixture
def vera() -> requests.Session:
    return login("vera@serenity.test")


def add_to_cart(session: requests.Session, product_id: str, quantity: int = 1) -> requests.Response:
    resp = api_request(session, "POST", "/cart/items", title=f"Добавить в корзину {product_id} x{quantity}",
                       json={"product_id": product_id, "quantity": quantity})
    assert resp.status_code == 200, f"корзина: {resp.status_code} {resp.text[:200]}"
    return resp


GUEST_CONTACTS = {"email": "olga@example.com", "name": "Ольга", "delivery_address": "Тула, ул. Садовая, 5"}
ADDRESS = {"delivery_address": "Москва, ул. Луговая, 1"}


def place_order(session: requests.Session, **body) -> requests.Response:
    return api_request(session, "POST", "/orders", title="Оформить заказ",
                       json={"delivery_option": "standard", **body})
