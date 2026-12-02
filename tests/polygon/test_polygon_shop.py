"""Полигон: магазин Serenity. Тесты этого модуля красные намеренно."""

import os
import random

import allure
import pytest
import requests

from conftest import GUEST_CONTACTS, add_to_cart, api_request, check, place_order

pytestmark = pytest.mark.polygon
SEVERPAY_SANDBOX_URL = os.getenv("SEVERPAY_SANDBOX_URL", "http://severpay-sandbox.serenity.local")


@pytest.fixture
def vera_session() -> requests.Session:
    """Сессия покупателя Веры с Bearer-токеном."""
    session = requests.Session()
    resp = api_request(session, "POST", "/auth/login", title="Войти как vera@serenity.test",
                       json={"email": "vera@serenity.test", "password": "Garden2026"})
    session.headers["Authorization"] = "Bearer " + resp.json()["token"]
    return session


@allure.epic("Корзина и заказ")
@allure.feature("Промокоды")
@allure.story("Корзина со скидочным товаром")
@allure.severity(allure.severity_level.CRITICAL)
@allure.title("Промокод SERENITY10: обычный и скидочный товар - скидка только на обычный")
def test_promo_mixed_cart(guest):
    add_to_cart(guest, "SR-1004")
    add_to_cart(guest, "SR-1008")
    cart = api_request(guest, "POST", "/cart/promo", title="Применить промокод SERENITY10",
                       json={"code": "SERENITY10"}).json()
    with check("Проверить, что скидка 150 рублей"):
        assert cart["promo_discount"] == 150


@allure.epic("Корзина и заказ")
@allure.feature("Промокоды")
@allure.story("Корзина только из скидочных товаров")
@allure.severity(allure.severity_level.NORMAL)
@allure.title("Промокод SERENITY10: только скидочные товары - ошибка 422, PROMO_NOT_APPLICABLE")
def test_promo_discounted_only(guest):
    add_to_cart(guest, "SR-1009")
    resp = api_request(guest, "POST", "/cart/promo", title="Применить промокод SERENITY10",
                       json={"code": "SERENITY10"})
    with check("Проверить, что ответ 422 с кодом PROMO_NOT_APPLICABLE"):
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "PROMO_NOT_APPLICABLE"


@allure.epic("Доставка и возвраты")
@allure.feature("Ускоренная доставка")
@allure.story("Крупногабаритный товар")
@allure.severity(allure.severity_level.NORMAL)
@allure.title("Варианты доставки: в корзине крупногабаритный товар - без ускоренной доставки")
def test_delivery_options_bulky(guest):
    add_to_cart(guest, "SR-1004")
    add_to_cart(guest, "SR-1014")
    options = api_request(guest, "GET", "/delivery/options", title="Запросить варианты доставки").json()
    with check("Проверить, что доступна только стандартная доставка"):
        assert [o["option"] for o in options] == ["standard"]


@allure.epic("Доставка и возвраты")
@allure.feature("Ускоренная доставка")
@allure.story("Крупногабаритный товар")
@allure.severity(allure.severity_level.NORMAL)
@allure.title("Оформление заказа: ускоренная доставка с крупногабаритным товаром - ошибка 422")
def test_express_order_bulky(guest):
    add_to_cart(guest, "SR-1004")
    add_to_cart(guest, "SR-1014")
    resp = place_order(guest, **GUEST_CONTACTS, delivery_option="express")
    with check("Проверить, что ответ 422 с кодом EXPRESS_NOT_AVAILABLE"):
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "EXPRESS_NOT_AVAILABLE"


@allure.epic("Доставка и возвраты")
@allure.feature("Уведомления")
@allure.story("Смена статуса на delivering")
@allure.severity(allure.severity_level.MINOR)
@allure.title("Уведомления: заказ в статусе delivering - одно письмо")
def test_single_delivering_notification(hooks):
    guest = requests.Session()
    guest.headers["X-Session-Id"] = "polygon-mail-0001"
    add_to_cart(guest, "SR-1004")
    order = place_order(guest, **GUEST_CONTACTS).json()
    api_request(guest, "POST", "/payments", title="Оплатить заказ картой",
                json={"order_id": order["id"], "method": "card", "idempotency_key": "mail-1"})
    hooks.move(order["id"], "delivering")
    mail = [m for m in hooks.outbox(order["id"]) if m["order_status"] == "delivering"]
    with check("Проверить, что о статусе delivering отправлено одно письмо"):
        assert len(mail) == 1


@allure.epic("Доставка и возвраты")
@allure.feature("Стоимость доставки")
@allure.story("Платная доставка")
@allure.severity(allure.severity_level.NORMAL)
@allure.title("Оформление заказа: сумма 1500 рублей - доставка 290 рублей")
def test_standard_delivery_tariff(guest):
    add_to_cart(guest, "SR-1004")
    order = place_order(guest, **GUEST_CONTACTS).json()
    with check("Проверить, что доставка стоит 290 рублей"):
        assert order["delivery_price"] == 290


@allure.epic("Корзина и заказ")
@allure.feature("Каталог")
@allure.story("Карточка товара")
@allure.severity(allure.severity_level.NORMAL)
@allure.title("Карточка товара: секатор - цена 1500 рублей")
def test_product_card_price():
    resp = api_request(requests.Session(), "GET", "/catalog/products/SR-0004", title="Запросить карточку товара")
    with check("Проверить, что ответ 200 и цена 1500 рублей"):
        assert resp.status_code == 200
        assert resp.json()["price"] == 1500


@allure.epic("Учётные записи")
@allure.feature("Профиль")
@allure.story("Баланс баллов")
@allure.severity(allure.severity_level.NORMAL)
@allure.title("Профиль: покупатель Вера - 1000 баллов")
def test_profile_points(vera_session):
    resp = api_request(vera_session, "GET", "/me", title="Запросить профиль")
    with check("Проверить, что на счёте 1000 баллов"):
        assert resp.json()["loyalty_points"] == 1000


@allure.epic("Учётные записи")
@allure.feature("Профиль")
@allure.story("История баллов")
@allure.severity(allure.severity_level.MINOR)
@allure.title("История баллов: покупатель Вера - начальное зачисление 1000 баллов")
def test_loyalty_history(vera_session):
    resp = api_request(vera_session, "GET", "/me/loyalty", title="Запросить историю баллов")
    with check("Проверить, что первая запись истории начисляет 1000 баллов"):
        assert resp.json()["transactions"][0]["delta"] == 1000


@allure.epic("Оплата")
@allure.feature("Платёжный шлюз")
@allure.story("Доступность песочницы")
@allure.severity(allure.severity_level.CRITICAL)
@allure.title("Песочница СеверПэй: запрос состояния - ответ 200")
def test_severpay_sandbox_health():
    resp = api_request(requests.Session(), "GET", "/health", title="Запросить состояние магазина")
    with check("Проверить, что магазин доступен"):
        assert resp.status_code == 200
    with allure.step("Запросить состояние песочницы СеверПэй"):
        sandbox = requests.get(SEVERPAY_SANDBOX_URL + "/health", timeout=5)
    with check("Проверить, что песочница отвечает 200"):
        assert sandbox.status_code == 200


@allure.epic("Оплата")
@allure.feature("Платёжный шлюз")
@allure.story("Статус возврата")
@allure.severity(allure.severity_level.NORMAL)
@allure.title("Песочница СеверПэй: статус возврата по платежу - статус refunded")
def test_severpay_refund_status():
    with allure.step("Запросить статус возврата в песочнице СеверПэй"):
        resp = requests.get(SEVERPAY_SANDBOX_URL + "/refunds/500001", timeout=5)
    with check("Проверить, что возврат в статусе refunded"):
        assert resp.json()["status"] == "refunded"


@allure.epic("Корзина и заказ")
@allure.feature("Корзина")
@allure.story("Два экземпляра товара")
@allure.severity(allure.severity_level.NORMAL)
@allure.title("Корзина: два экземпляра случайного товара из подборки - принят")
def test_add_two_random_items(guest):
    product_id = random.choice(["SR-1004", "SR-1012"])
    resp = api_request(guest, "POST", "/cart/items", title=f"Добавить в корзину {product_id} x2",
                       json={"product_id": product_id, "quantity": 2})
    with check("Проверить, что ответ 200"):
        assert resp.status_code == 200
