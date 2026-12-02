"""Корзина и оформление заказа: минимальная сумма, промокоды, доставка, остатки, гостевой заказ."""

import allure
import pytest

from conftest import ADDRESS, GUEST_CONTACTS, add_to_cart, api_request, check, place_order


@allure.epic("Корзина и заказ")
@allure.feature("Минимальная сумма заказа")
@allure.story("Сумма меньше 700 рублей")
@allure.severity(allure.severity_level.CRITICAL)
@allure.title("Оформление заказа: сумма 350 рублей - ошибка 422, MIN_ORDER_AMOUNT")
@pytest.mark.regression
def test_order_below_minimum(guest):
    add_to_cart(guest, "SR-1002")
    resp = place_order(guest, **GUEST_CONTACTS)
    with check("Проверить, что ответ 422 с кодом MIN_ORDER_AMOUNT"):
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "MIN_ORDER_AMOUNT"


@allure.epic("Корзина и заказ")
@allure.feature("Минимальная сумма заказа")
@allure.story("Промокод опускает сумму ниже минимума")
@allure.severity(allure.severity_level.CRITICAL)
@allure.issue("SHOP-106")
@allure.title("Оформление заказа: промокод опускает сумму до 500 рублей - ошибка 422, MIN_ORDER_AMOUNT")
@allure.description(
    "Что проверяем:\n"
    "- минимальная сумма заказа считается после применения промокода\n"
    "\n"
    "Предусловия:\n"
    "- корзина на 800 рублей, промокод GARDEN300\n"
    "\n"
    "Ожидаемый результат:\n"
    "- заказ не оформлен, ответ 422 с кодом MIN_ORDER_AMOUNT"
)
@pytest.mark.regression
def test_order_minimum_after_promo(guest):
    add_to_cart(guest, "SR-1003")
    add_to_cart(guest, "SR-1001")
    cart = api_request(guest, "POST", "/cart/promo", title="Применить промокод GARDEN300",
                       json={"code": "GARDEN300"}).json()
    with check("Проверить, что сумма корзины после промокода 500 рублей"):
        assert cart["total"] == 500
    resp = place_order(guest, **GUEST_CONTACTS)
    with check("Проверить, что ответ 422 с кодом MIN_ORDER_AMOUNT"):
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "MIN_ORDER_AMOUNT"


@allure.epic("Корзина и заказ")
@allure.feature("Промокоды")
@allure.story("Процентный промокод")
@allure.severity(allure.severity_level.NORMAL)
@allure.title("Промокод SERENITY10: товары без скидки - скидка 10 процентов")
@pytest.mark.regression
def test_percent_promo_on_regular_items(guest):
    add_to_cart(guest, "SR-1004", 2)
    cart = api_request(guest, "POST", "/cart/promo", title="Применить промокод SERENITY10",
                       json={"code": "SERENITY10"}).json()
    with check("Проверить, что скидка 300 рублей и итог 2700 рублей"):
        assert cart["promo_discount"] == 300
        assert cart["total"] == 2700


@allure.epic("Корзина и заказ")
@allure.feature("Остатки")
@allure.story("Товар закончился")
@allure.severity(allure.severity_level.NORMAL)
@allure.title("Корзина: товар с нулевым остатком - ошибка 409, OUT_OF_STOCK")
@pytest.mark.regression
def test_add_out_of_stock_product(guest):
    resp = api_request(guest, "POST", "/cart/items", title="Добавить в корзину SR-1013 x1",
                       json={"product_id": "SR-1013", "quantity": 1})
    with check("Проверить, что ответ 409 с кодом OUT_OF_STOCK"):
        assert resp.status_code == 409
        assert resp.json()["error"]["code"] == "OUT_OF_STOCK"


@allure.epic("Корзина и заказ")
@allure.feature("Гостевой заказ")
@allure.story("Оформление без регистрации")
@allure.severity(allure.severity_level.BLOCKER)
@allure.title("Гостевой заказ: почта, имя и адрес - статус new")
@pytest.mark.smoke
def test_guest_order(guest):
    add_to_cart(guest, "SR-1004")
    resp = place_order(guest, **GUEST_CONTACTS)
    with check("Проверить, что заказ оформлен в статусе new на 1799 рублей"):
        assert resp.status_code == 201
        assert resp.json()["status"] == "new"
        assert resp.json()["total"] == 1799


@allure.epic("Корзина и заказ")
@allure.feature("Гостевой заказ")
@allure.story("Почта с плюсом")
@allure.severity(allure.severity_level.CRITICAL)
@allure.issue("SHOP-128")
@allure.title("Гостевой заказ: почта с плюсом - сохранён с исходной почтой")
@allure.description(
    "Что проверяем:\n"
    "- адрес вида имя+метка@домен не меняется ни в заказе, ни в уведомлении\n"
    "\n"
    "Ожидаемый результат:\n"
    "- email заказа и получатель уведомления совпадают с введённым адресом"
)
@pytest.mark.regression
def test_guest_email_with_plus(guest, hooks):
    add_to_cart(guest, "SR-1004")
    order = place_order(guest, **{**GUEST_CONTACTS, "email": "olga+garden@example.com"}).json()
    with check("Проверить, что в заказе почта olga+garden@example.com"):
        assert order["email"] == "olga+garden@example.com"
    mail = hooks.outbox(order["id"])
    with check("Проверить, что уведомление адресовано olga+garden@example.com"):
        assert {m["recipient"] for m in mail} == {"olga+garden@example.com"}


@allure.epic("Корзина и заказ")
@allure.feature("Баллы лояльности")
@allure.story("Списание баллов")
@allure.severity(allure.severity_level.NORMAL)
@allure.title("Оформление заказа: 500 баллов при лимите 1050 - итог меньше на 500 рублей")
@pytest.mark.regression
def test_spend_points_within_limit(vera):
    add_to_cart(vera, "SR-1025")
    resp = place_order(vera, **ADDRESS, loyalty_points=500)
    with check("Проверить, что списано 500 баллов и итог 3000 рублей"):
        assert resp.status_code == 201
        assert resp.json()["loyalty_points_spent"] == 500
        assert resp.json()["total"] == 3000
