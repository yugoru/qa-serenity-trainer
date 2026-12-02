"""Оплата, доставка, отмена и возврат заказа."""

import allure
import pytest

from conftest import ADDRESS, add_to_cart, api_request, check, place_order


def paid_order(session, product_id: str = "SR-1004") -> dict:
    add_to_cart(session, product_id)
    order = place_order(session, **ADDRESS).json()
    api_request(session, "POST", "/payments", title="Оплатить заказ картой",
                json={"order_id": order["id"], "method": "card", "idempotency_key": "pay-" + order["id"]})
    return order


@allure.epic("Оплата")
@allure.feature("Идемпотентность оплаты")
@allure.story("Повторная оплата без ключа")
@allure.severity(allure.severity_level.BLOCKER)
@allure.issue("SHOP-101")
@allure.title("Оплата: повторный запрос без idempotency_key - одно списание")
@allure.description(
    "Что проверяем:\n"
    "- повторное нажатие кнопки оплаты не создаёт второго платежа, даже если клиент не прислал ключ\n"
    "\n"
    "Ожидаемый результат:\n"
    "- оба ответа содержат один и тот же платёж, у заказа одна запись об оплате"
)
@pytest.mark.regression
def test_repeat_payment_without_key(anna):
    add_to_cart(anna, "SR-1004")
    order = place_order(anna, **ADDRESS).json()
    first = api_request(anna, "POST", "/payments", title="Оплатить заказ картой",
                        json={"order_id": order["id"], "method": "card"}).json()
    second = api_request(anna, "POST", "/payments", title="Оплатить заказ картой повторно",
                         json={"order_id": order["id"], "method": "card"}).json()
    with check("Проверить, что второй ответ возвращает тот же платёж"):
        assert second["id"] == first["id"]
    payments = api_request(anna, "GET", f"/orders/{order['id']}", title="Запросить заказ").json()["payments"]
    with check("Проверить, что у заказа одна запись об оплате"):
        assert len(payments) == 1


@allure.epic("Оплата")
@allure.feature("Оплата картой")
@allure.story("Статус после оплаты")
@allure.severity(allure.severity_level.BLOCKER)
@allure.title("Оплата картой: новый заказ - статус paid")
@pytest.mark.smoke
def test_card_payment_marks_order_paid(anna):
    order = paid_order(anna)
    resp = api_request(anna, "GET", f"/orders/{order['id']}", title="Запросить заказ")
    with check("Проверить, что заказ в статусе paid"):
        assert resp.json()["status"] == "paid"


@allure.epic("Доставка и возвраты")
@allure.feature("Стоимость доставки")
@allure.story("Платная доставка")
@allure.severity(allure.severity_level.NORMAL)
@allure.title("Варианты доставки: корзина на 1500 рублей - стандартная доставка 299 рублей")
@pytest.mark.regression
def test_standard_delivery_price_below_threshold(guest):
    add_to_cart(guest, "SR-1004")
    options = api_request(guest, "GET", "/delivery/options", title="Запросить варианты доставки").json()
    prices = {o["option"]: o["price"] for o in options}
    with check("Проверить, что стандартная доставка стоит 299 рублей, ускоренная 499 рублей"):
        assert prices == {"standard": 299, "express": 499}


@allure.epic("Доставка и возвраты")
@allure.feature("Стоимость доставки")
@allure.story("Бесплатная доставка")
@allure.severity(allure.severity_level.NORMAL)
@allure.title("Варианты доставки: корзина на 3500 рублей - стандартная доставка бесплатно")
@pytest.mark.regression
def test_free_delivery_above_threshold(guest):
    add_to_cart(guest, "SR-1025")
    options = api_request(guest, "GET", "/delivery/options", title="Запросить варианты доставки").json()
    prices = {o["option"]: o["price"] for o in options}
    with check("Проверить, что стандартная доставка стоит 0 рублей"):
        assert prices["standard"] == 0


@allure.epic("Доставка и возвраты")
@allure.feature("Отмена заказа")
@allure.story("Отмена до передачи курьеру")
@allure.severity(allure.severity_level.CRITICAL)
@allure.title("Отмена заказа: заказ в статусе new - статус cancelled")
@pytest.mark.regression
def test_cancel_new_order(anna):
    add_to_cart(anna, "SR-1004")
    order = place_order(anna, **ADDRESS).json()
    resp = api_request(anna, "POST", f"/orders/{order['id']}/cancel", title="Отменить заказ")
    with check("Проверить, что заказ в статусе cancelled"):
        assert resp.status_code == 200
        assert resp.json()["status"] == "cancelled"


@allure.epic("Доставка и возвраты")
@allure.feature("Отмена заказа")
@allure.story("Отмена во время доставки")
@allure.severity(allure.severity_level.CRITICAL)
@allure.title("Отмена заказа: заказ в статусе delivering - ошибка 409, ORDER_ALREADY_SHIPPED")
@pytest.mark.regression
def test_cancel_while_delivering(anna, hooks):
    order = paid_order(anna)
    hooks.move(order["id"], "delivering")
    resp = api_request(anna, "POST", f"/orders/{order['id']}/cancel", title="Отменить заказ")
    with check("Проверить, что ответ 409 с кодом ORDER_ALREADY_SHIPPED"):
        assert resp.status_code == 409
        assert resp.json()["error"]["code"] == "ORDER_ALREADY_SHIPPED"


@allure.epic("Доставка и возвраты")
@allure.feature("Возвраты")
@allure.story("Возврат в течение 30 дней")
@allure.severity(allure.severity_level.NORMAL)
@allure.title("Возврат заказа: 29 дней после получения - принят")
@pytest.mark.regression
def test_return_within_period(anna, hooks):
    order = paid_order(anna)
    hooks.move(order["id"], "delivered")
    hooks.advance(days=29)
    resp = api_request(anna, "POST", f"/orders/{order['id']}/returns", title="Оформить возврат заказа",
                       json={"reason": "Не подошёл размер"})
    with check("Проверить, что возврат оформлен на 1799 рублей"):
        assert resp.status_code == 201
        assert resp.json()["refund_amount"] == 1799


@allure.epic("Доставка и возвраты")
@allure.feature("Ускоренная доставка")
@allure.story("Обычный товар")
@allure.severity(allure.severity_level.NORMAL)
@allure.title("Оформление заказа: ускоренная доставка обычного товара - доставка 499 рублей")
@pytest.mark.regression
def test_express_order_regular_item(anna):
    add_to_cart(anna, "SR-1004")
    resp = place_order(anna, **ADDRESS, delivery_option="express")
    with check("Проверить, что заказ оформлен с доставкой за 499 рублей"):
        assert resp.status_code == 201
        assert resp.json()["delivery_price"] == 499
