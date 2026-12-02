"""Checkout, payments, status machine, cancel, returns, notifications (BR-6..BR-11, BR-14, BR-15, BR-19..BR-25)."""

import re

from support import Api, err_code

GUEST = {"email": "olga@example.com", "name": "Ольга", "delivery_address": "Тула, ул. Садовая, 5"}
ADDRESS = {"delivery_address": "Москва, ул. Луговая, 1"}


def fill(client: Api, *items: tuple[str, int]) -> None:
    for pid, qty in items:
        r = client.post("/cart/items", json={"product_id": pid, "quantity": qty})
        assert r.status_code == 200, r.text


def order(client: Api, **body) -> dict:
    r = client.post("/orders", json={"delivery_option": "standard", **body})
    assert r.status_code == 201, r.text
    return r.json()


def test_guest_order_happy_path(guest: Api, hooks):
    fill(guest, ("SR-1004", 1))
    o = order(guest, **GUEST)
    assert o["status"] == "new" and o["is_guest"] and o["email"] == "olga@example.com"
    assert o["goods_total"] == 1500 and o["delivery_price"] == 299 and o["total"] == 1799
    assert o["loyalty_points_earned"] == 0
    assert guest.get("/cart").json()["items"] == []
    assert guest.get(f"/orders/{o['id']}").json()["id"] == o["id"]
    mail = hooks.outbox(order_id=o["id"])
    assert [(m["channel"], m["recipient"], m["order_status"]) for m in mail] == [("email", "olga@example.com", "new")]


def test_guest_order_requires_contacts(guest: Api):
    fill(guest, ("SR-1004", 1))
    r = guest.post("/orders", json={"delivery_option": "standard", **ADDRESS})
    assert r.status_code == 422 and err_code(r) == "VALIDATION_ERROR"
    r = guest.post("/orders", json={"delivery_option": "standard", **GUEST, "email": "broken"})
    assert err_code(r) == "VALIDATION_ERROR"
    assert guest.post("/orders", json={"delivery_option": "courier", **GUEST}).status_code == 422


def test_guest_cannot_spend_points(guest: Api):
    fill(guest, ("SR-1004", 1))
    r = guest.post("/orders", json={"delivery_option": "standard", **GUEST, "loyalty_points": 10})
    assert r.status_code == 422 and err_code(r) == "LOYALTY_NOT_AVAILABLE"


def test_empty_cart_and_min_amount(guest: Api):
    assert err_code(guest.post("/orders", json={"delivery_option": "standard", **GUEST})) == "CART_EMPTY"
    fill(guest, ("SR-1002", 1))
    r = guest.post("/orders", json={"delivery_option": "standard", **GUEST})
    assert r.status_code == 422 and err_code(r) == "MIN_ORDER_AMOUNT"


def test_express_order(anna: Api):
    fill(anna, ("SR-1004", 1))
    o = order(anna, delivery_option="express", **ADDRESS)
    assert o["delivery_option"] == "express" and o["delivery_price"] == 499 and o["email"] == "anna@serenity.test"


def test_free_delivery_above_threshold(anna: Api):
    fill(anna, ("SR-1025", 1))
    assert order(anna, **ADDRESS)["delivery_price"] == 0


def test_promo_goes_into_order(anna: Api):
    fill(anna, ("SR-1004", 2))
    anna.post("/cart/promo", json={"code": "SUMMER15"})
    o = order(anna, **ADDRESS)
    assert o["promo_code"] == "SUMMER15" and o["promo_discount"] == 450 and o["goods_total"] == 2550


def test_loyalty_points_spend_and_limits(vera: Api):
    fill(vera, ("SR-1025", 1))  # 3500, limit 30% = 1050
    r = vera.post("/orders", json={"delivery_option": "standard", **ADDRESS, "loyalty_points": 2000})
    assert r.status_code == 422 and err_code(r) == "LOYALTY_LIMIT_EXCEEDED"
    o = order(vera, **ADDRESS, loyalty_points=500)
    assert o["loyalty_points_spent"] == 500 and o["total"] == 3000
    assert vera.get("/me").json()["loyalty_points"] == 500


def test_insufficient_points(anna: Api):
    fill(anna, ("SR-1025", 1))
    r = anna.post("/orders", json={"delivery_option": "standard", **ADDRESS, "loyalty_points": 600})
    assert r.status_code == 422 and err_code(r) == "INSUFFICIENT_POINTS"


def test_out_of_stock_at_checkout(hooks):
    first, second = Api().guest(), Api().guest()
    fill(first, ("SR-1012", 1), ("SR-1004", 1))
    fill(second, ("SR-1012", 1), ("SR-1004", 1))
    order(first, **GUEST)
    r = second.post("/orders", json={"delivery_option": "standard", **GUEST})
    assert r.status_code == 409 and err_code(r) == "OUT_OF_STOCK"


def test_my_orders_and_access(anna: Api, hooks):
    fill(anna, ("SR-1004", 1))
    o1 = order(anna, **ADDRESS)
    fill(anna, ("SR-1003", 2))
    o2 = order(anna, **ADDRESS)
    assert [o["id"] for o in anna.get("/orders").json()] == [o2["id"], o1["id"]]
    assert err_code(anna.get("/orders/999999")) == "NOT_FOUND"
    assert err_code(Api().get(f"/orders/{o1['id']}")) == "UNAUTHORIZED"
    assert err_code(Api().guest().get(f"/orders/{o1['id']}")) == "FORBIDDEN"
    assert err_code(Api().guest().get("/orders")) == "UNAUTHORIZED"


def test_card_payment_accrues_points(anna: Api, hooks):
    fill(anna, ("SR-1025", 1))
    o = order(anna, **ADDRESS)
    p = anna.post("/payments", json={"order_id": o["id"], "method": "card", "idempotency_key": "k-1"})
    assert p.status_code == 200 and p.json()["status"] == "succeeded" and p.json()["amount"] == 3500
    paid = anna.get(f"/orders/{o['id']}").json()
    assert paid["status"] == "paid" and paid["loyalty_points_earned"] == 35
    assert anna.get("/me").json()["loyalty_points"] == 535
    assert [m["order_status"] for m in hooks.outbox(order_id=o["id"]) if m["channel"] == "email"] == ["new", "paid"]
    assert any(m["channel"] == "push" for m in hooks.outbox(order_id=o["id"]))


def test_payment_idempotency_same_key(anna: Api):
    fill(anna, ("SR-1004", 1))
    o = order(anna, **ADDRESS)
    body = {"order_id": o["id"], "method": "card", "idempotency_key": "double-click"}
    first, second = anna.post("/payments", json=body).json(), anna.post("/payments", json=body).json()
    assert first["id"] == second["id"]
    assert len(anna.get(f"/orders/{o['id']}").json()["payments"]) == 1


def test_gateway_timeout_then_confirmation(guest: Api, hooks):
    fill(guest, ("SR-1004", 1))
    o = order(guest, **GUEST)
    hooks.gateway_timeout()
    r = guest.post("/payments", json={"order_id": o["id"], "method": "sbp"})
    assert r.status_code == 504 and err_code(r) == "PAYMENT_TIMEOUT"
    assert guest.get(f"/orders/{o['id']}").json()["status"] == "awaiting_payment_confirmation"
    assert err_code(guest.post("/payments", json={"order_id": o["id"], "method": "sbp"})) == "PAYMENT_PENDING"
    hooks.move(o["id"], "paid")
    after = guest.get(f"/orders/{o['id']}").json()
    assert after["status"] == "paid" and after["payments"][0]["status"] == "succeeded"


def test_payment_validation_and_errors(anna: Api):
    r = anna.post("/payments", json={"order_id": "1", "method": "cash"}, headers={"Accept-Language": "en"})
    assert r.status_code == 422 and err_code(r) == "VALIDATION_ERROR"
    assert not re.search("[а-яА-Я]", r.json()["error"]["message"])
    assert err_code(anna.post("/payments", json={"order_id": "424242", "method": "card"})) == "NOT_FOUND"
    assert anna.post("/payments", data="not json", headers={"Content-Type": "application/json"}).status_code == 422


def test_cancel_paid_order_refunds(anna: Api, hooks):
    fill(anna, ("SR-1004", 1))
    o = order(anna, **ADDRESS)
    anna.post("/payments", json={"order_id": o["id"], "method": "sbp", "idempotency_key": "c-1"})
    c = anna.post(f"/orders/{o['id']}/cancel")
    assert c.status_code == 200 and c.json()["status"] == "cancelled"
    assert c.json()["payments"][0]["status"] == "refunded" and c.json()["payments"][0]["refund_due_days"] == 3
    assert anna.get("/me").json()["loyalty_points"] == 500  # 15 earned points reversed
    r = anna.post(f"/orders/{o['id']}/cancel")
    assert r.status_code == 409 and err_code(r) == "ORDER_NOT_CANCELLABLE"
    assert err_code(anna.post("/payments", json={"order_id": o["id"], "method": "card"})) == "ORDER_NOT_PAYABLE"


def test_cancel_restores_stock(hooks):
    g = Api().guest()
    fill(g, ("SR-1012", 1), ("SR-1004", 1))
    o = order(g, **GUEST)
    assert g.post(f"/orders/{o['id']}/cancel").status_code == 200
    g2 = Api().guest()
    fill(g2, ("SR-1012", 1), ("SR-1004", 1))
    order(g2, **GUEST)


def test_no_cancel_while_delivering(anna: Api, hooks):
    fill(anna, ("SR-1004", 1))
    o = order(anna, **ADDRESS)
    anna.post("/payments", json={"order_id": o["id"], "method": "card", "idempotency_key": "d-1"})
    hooks.move(o["id"], "delivered")
    r = anna.post(f"/orders/{o['id']}/cancel")
    assert r.status_code == 409 and err_code(r) == "ORDER_ALREADY_SHIPPED"


def test_return_within_30_days(anna: Api, hooks):
    fill(anna, ("SR-1004", 1))
    o = order(anna, **ADDRESS)
    assert err_code(anna.post(f"/orders/{o['id']}/returns", json={})) == "RETURN_NOT_ALLOWED"
    anna.post("/payments", json={"order_id": o["id"], "method": "card", "idempotency_key": "r-1"})
    hooks.move(o["id"], "delivered")
    hooks.advance(days=29, hours=23)
    r = anna.post(f"/orders/{o['id']}/returns", json={"reason": "Не подошёл размер"})
    assert r.status_code == 201 and r.json()["refund_amount"] == 1799
    after = anna.get(f"/orders/{o['id']}").json()
    assert after["status"] == "returned" and after["payments"][0]["status"] == "refunded"


def test_return_after_30_days(anna: Api, hooks):
    fill(anna, ("SR-1004", 1))
    o = order(anna, **ADDRESS)
    hooks.move(o["id"], "delivered")
    hooks.advance(days=30, minutes=1)
    r = anna.post(f"/orders/{o['id']}/returns")
    assert r.status_code == 409 and err_code(r) == "RETURN_PERIOD_EXPIRED"


def test_status_notifications_full_cycle(anna: Api, hooks):
    anna.patch("/me", json={"push_notifications": False})
    fill(anna, ("SR-1004", 1))
    o = order(anna, **ADDRESS)
    anna.post("/payments", json={"order_id": o["id"], "method": "card", "idempotency_key": "n-1"})
    hooks.move(o["id"], "handed_to_delivery")
    statuses = [m["order_status"] for m in hooks.outbox(order_id=o["id"])]
    assert statuses == ["new", "paid", "handed_to_delivery"]
