"""Учётные записи: регистрация, подтверждение, вход, объединение корзин."""

import re

import allure
import pytest
import requests

from conftest import add_to_cart, api_request, check, login


@allure.epic("Учётные записи")
@allure.feature("Регистрация")
@allure.story("Регистрация по почте")
@allure.severity(allure.severity_level.BLOCKER)
@allure.title("Регистрация: новая почта и надёжный пароль - статус pending_confirmation")
@pytest.mark.smoke
def test_register_new_account():
    resp = api_request(requests.Session(), "POST", "/auth/register", title="Зарегистрировать покупателя",
                       json={"email": "irina@example.com", "password": "Sunflower42"})
    with check("Проверить, что ответ 201 и учётная запись ждёт подтверждения"):
        assert resp.status_code == 201
        assert resp.json()["status"] == "pending_confirmation"


@allure.epic("Учётные записи")
@allure.feature("Регистрация")
@allure.story("Правила пароля")
@allure.severity(allure.severity_level.NORMAL)
@allure.title("Регистрация: пароль без цифры - ошибка 422, VALIDATION_ERROR")
@pytest.mark.regression
def test_register_password_without_digit():
    resp = api_request(requests.Session(), "POST", "/auth/register", title="Зарегистрировать покупателя",
                       json={"email": "irina@example.com", "password": "OnlyLettersHere"})
    with check("Проверить, что ответ 422 с кодом VALIDATION_ERROR"):
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "VALIDATION_ERROR"


@allure.epic("Учётные записи")
@allure.feature("Регистрация")
@allure.story("Подтверждение по ссылке")
@allure.severity(allure.severity_level.CRITICAL)
@allure.title("Подтверждение регистрации: токен из письма - статус active")
@pytest.mark.regression
def test_confirm_account(hooks):
    session = requests.Session()
    api_request(session, "POST", "/auth/register", title="Зарегистрировать покупателя",
                json={"email": "irina@example.com", "password": "Sunflower42"})
    mail = api_request(session, "GET", "/trainer/test-api/outbox", title="Запросить письмо с подтверждением",
                       params={"recipient": "irina@example.com"}).json()
    token = re.search(r"token=([\w-]+)", mail[-1]["body"]).group(1)
    resp = api_request(session, "POST", "/auth/confirm", title="Подтвердить учётную запись",
                       json={"token": token})
    with check("Проверить, что учётная запись в статусе active"):
        assert resp.status_code == 200
        assert resp.json()["status"] == "active"


@allure.epic("Учётные записи")
@allure.feature("Вход")
@allure.story("Блокировка после неудачных попыток")
@allure.severity(allure.severity_level.CRITICAL)
@allure.title("Вход: пять неверных паролей подряд - ошибка 423, ACCOUNT_LOCKED")
@pytest.mark.regression
def test_login_locked_after_five_failures():
    session = requests.Session()
    for attempt in range(1, 6):
        api_request(session, "POST", "/auth/login", title=f"Войти с неверным паролем, попытка {attempt}",
                    json={"email": "boris@serenity.test", "password": "Wrong12345"})
    resp = api_request(session, "POST", "/auth/login", title="Войти с верным паролем",
                       json={"email": "boris@serenity.test", "password": "Garden2026"})
    with check("Проверить, что ответ 423 с кодом ACCOUNT_LOCKED"):
        assert resp.status_code == 423
        assert resp.json()["error"]["code"] == "ACCOUNT_LOCKED"


@allure.epic("Учётные записи")
@allure.feature("Объединение корзин")
@allure.story("Новый товар из анонимной корзины")
@allure.severity(allure.severity_level.NORMAL)
@allure.title("Объединение корзин: товар из анонимной корзины - сохранён в корзине покупателя")
@pytest.mark.regression
def test_cart_merge_adds_new_product(guest):
    add_to_cart(guest, "SR-1004")
    login("gleb@serenity.test", session=guest)
    cart = api_request(guest, "GET", "/cart", title="Запросить корзину покупателя").json()
    quantities = {item["product_id"]: item["quantity"] for item in cart["items"]}
    with check("Проверить, что в корзине сохранённые товары и товар из анонимной корзины"):
        assert quantities == {"SR-1001": 2, "SR-1019": 1, "SR-1004": 1}
