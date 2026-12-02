"""Orders: checkout (BR-6..BR-8, BR-20, BR-22, BR-23), status machine, cancel (BR-14/15), returns (BR-25)."""

from __future__ import annotations

import re
import time
from datetime import timedelta
from decimal import ROUND_FLOOR, Decimal
from typing import Any

from ..core import Ctx
from ..errors import ApiError, forbidden, not_found
from .cart import CartState, current_state
from .catalog import money

MIN_ORDER_AMOUNT = Decimal("700")
FREE_DELIVERY_FROM = Decimal("3000")
STANDARD_PRICE = Decimal("299")
EXPRESS_PRICE = Decimal("499")
DELIVERY_DAYS = {"standard": 3, "express": 1}
LOYALTY_SHARE = Decimal("0.3")
RETURN_PERIOD = timedelta(days=30)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

FLOW = ["new", "paid", "handed_to_delivery", "delivering", "delivered"]
CANCELLABLE = {"new", "awaiting_payment_confirmation", "paid"}
SUBJECTS = {
    "new": ("Заказ {id} оформлен", "Спасибо за заказ в Serenity! Сумма к оплате: {total} руб."),
    "awaiting_payment_confirmation": ("Заказ {id} ожидает подтверждения оплаты", "Мы ждём ответа платёжного шлюза."),
    "paid": ("Заказ {id} оплачен", "Оплата получена, готовим заказ к отправке."),
    "handed_to_delivery": ("Заказ {id} передан в службу доставки", "Заказ передан курьерской службе."),
    "delivering": ("Заказ {id} доставляется", "Курьер везёт ваш заказ."),
    "delivered": ("Заказ {id} доставлен", "Заказ доставлен. Возврат возможен в течение 30 дней."),
    "cancelled": ("Заказ {id} отменён", "Заказ отменён. Если он был оплачен, деньги вернутся на счёт."),
    "returned": ("Возврат по заказу {id} оформлен", "Возврат принят, деньги вернутся на счёт."),
}


# ---------- helpers -------------------------------------------------------

def floor_int(value: Decimal) -> int:
    return int(value.to_integral_value(rounding=ROUND_FLOOR))


def standard_delivery_price(ctx: Ctx, goods_total: Decimal) -> Decimal:
    free = goods_total >= FREE_DELIVERY_FROM
    if ctx.rules.on("5b6a7057") and goods_total == FREE_DELIVERY_FROM:
        free = False
        ctx.rules.hit("5b6a7057")
    return Decimal("0") if free else STANDARD_PRICE


def express_allowed(ctx: Ctx, state: CartState) -> bool:
    if not state.has_bulky:
        return True
    if ctx.rules.on("c1fa2c58"):
        ctx.rules.hit("c1fa2c58")
        return True
    return False


def delivery_options(ctx: Ctx, state: CartState | None) -> list[dict[str, Any]]:
    if state is None:
        return [
            {"option": "standard", "price": money(STANDARD_PRICE), "days": DELIVERY_DAYS["standard"]},
            {"option": "express", "price": money(EXPRESS_PRICE), "days": DELIVERY_DAYS["express"]},
        ]
    options = [
        {"option": "standard", "price": money(standard_delivery_price(ctx, state.total)), "days": DELIVERY_DAYS["standard"]}
    ]
    if express_allowed(ctx, state):
        options.append({"option": "express", "price": money(EXPRESS_PRICE), "days": DELIVERY_DAYS["express"]})
    return options


def notify(ctx: Ctx, order: dict[str, Any], status: str) -> None:
    subject_t, body_t = SUBJECTS[status]
    subject = subject_t.format(id=order["id"])
    body = body_t.format(id=order["id"], total=money(order["total"]))
    recipients = [("email", order["email"])]
    if order["user_id"] is not None:
        push = ctx.one("SELECT push_notifications FROM users WHERE id = :u", u=order["user_id"])
        if push and push["push_notifications"]:
            recipients.append(("push", f"user:{order['user_id']}"))
    copies = 1
    if status == "delivering" and ctx.rules.on("f42e1cef"):
        copies = 2
        ctx.rules.hit("f42e1cef")
    for _ in range(copies):
        for channel, recipient in recipients:
            ctx.q(
                "INSERT INTO outbox (channel, recipient, kind, order_id, order_status, subject, body, created_at)"
                " VALUES (:ch, :r, 'order_status', :o, :st, :sub, :b, :n)",
                ch=channel, r=recipient, o=order["id"], st=status, sub=subject, b=body, n=ctx.now,
            )


def set_status(ctx: Ctx, order: dict[str, Any], status: str) -> dict[str, Any]:
    delivered_at = ctx.now if status == "delivered" else order["delivered_at"]
    ctx.q(
        "UPDATE orders SET status = :s, delivered_at = :d WHERE id = :id", s=status, d=delivered_at, id=order["id"]
    )
    order = {**order, "status": status, "delivered_at": delivered_at}
    notify(ctx, order, status)
    return order


def add_loyalty(ctx: Ctx, user_id: int, delta: int, reason: str, order_id: int | None) -> None:
    if delta == 0:
        return
    ctx.q("UPDATE users SET loyalty_points = loyalty_points + :d WHERE id = :u", d=delta, u=user_id)
    ctx.q(
        "INSERT INTO loyalty_tx (user_id, delta, reason, order_id, created_at) VALUES (:u, :d, :r, :o, :n)",
        u=user_id, d=delta, r=reason, o=order_id, n=ctx.now,
    )


def accrue_points(ctx: Ctx, order: dict[str, Any]) -> dict[str, Any]:
    """BR-19: 1 point per full 100 RUB of goods, after payment; guests get none."""
    earned = floor_int(order["goods_total"] / 100)
    if order["user_id"] is None:
        if not ctx.rules.on("ce79b5d4") or earned == 0:
            return order
        ctx.rules.hit("ce79b5d4")
    if earned:
        ctx.q("UPDATE orders SET points_earned = :e WHERE id = :id", e=earned, id=order["id"])
        if order["user_id"] is not None:
            add_loyalty(ctx, order["user_id"], earned, "earned", order["id"])
    return {**order, "points_earned": earned}


# ---------- read ----------------------------------------------------------

def order_view(ctx: Ctx, order: dict[str, Any]) -> dict[str, Any]:
    items = ctx.all("SELECT * FROM order_items WHERE order_id = :o ORDER BY id", o=order["id"])
    payments = ctx.all("SELECT * FROM payments WHERE order_id = :o ORDER BY id", o=order["id"])
    view: dict[str, Any] = {
        "id": str(order["id"]),
        "status": order["status"],
        "is_guest": order["user_id"] is None,
        "email": order["email"],
        "name": order["name"],
        "delivery_address": order["delivery_address"],
        "items": [
            {
                "product_id": i["product_id"],
                "title": i["title"],
                "quantity": i["quantity"],
                "price": money(i["price"]),
                "line_total": money(i["line_total"]),
                "discounted": i["discounted"],
            }
            for i in items
        ],
        "subtotal": money(order["subtotal"]),
        "promo_code": order["promo_code"],
        "promo_discount": money(order["promo_discount"]),
        "goods_total": money(order["goods_total"]),
        "delivery_option": order["delivery_option"],
        "delivery_price": money(order["delivery_price"]),
        "loyalty_points_spent": order["points_spent"],
        "loyalty_points_earned": order["points_earned"],
        "total": money(order["total"]),
        "payments": [payment_view(p) for p in payments],
        "created_at": order["created_at"].isoformat(),
        "delivered_at": order["delivered_at"].isoformat() if order["delivered_at"] else None,
    }
    if ctx.rules.on("d7bff3d3"):
        view["purchase_cost"] = money(order["cost_total"])
        ctx.rules.hit("d7bff3d3")
    return view


def payment_view(p: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(p["id"]),
        "order_id": str(p["order_id"]),
        "method": p["method"],
        "amount": money(p["amount"]),
        "status": p["status"],
        "idempotency_key": p["idempotency_key"],
        "created_at": p["created_at"].isoformat(),
        "refund_due_days": p["refund_due_days"],
    }


def _owns(ctx: Ctx, order: dict[str, Any]) -> bool:
    c = ctx.caller
    if c.is_user:
        return order["user_id"] == c.user_id
    return order["user_id"] is None and order["session_id"] == c.session_id


def load_order(ctx: Ctx, order_id: str, *, lock: bool = False, viewing: bool = False) -> dict[str, Any]:
    if not order_id.isdigit() or len(order_id) > 12:
        raise not_found("order_not_found")
    order = ctx.one(
        "SELECT * FROM orders WHERE id = :id" + (" FOR UPDATE" if lock else ""), id=int(order_id)
    )
    if not order:
        raise not_found("order_not_found")
    if not _owns(ctx, order):
        if viewing and ctx.caller.is_user and ctx.rules.on("12258a1f"):
            ctx.rules.hit("12258a1f")
            return order
        raise forbidden()
    return order


def list_orders(ctx: Ctx) -> list[dict[str, Any]]:
    rows = ctx.all("SELECT * FROM orders WHERE user_id = :u ORDER BY id DESC", u=ctx.caller.user_id)
    return [order_view(ctx, r) for r in rows]


# ---------- checkout ------------------------------------------------------

def _warehouse_confirm(ctx: Ctx) -> None:
    """Round trip to the warehouse system before stock is written off."""
    latency = ctx.shop.settings.warehouse_latency_ms
    if latency > 0:
        time.sleep(latency / 1000)


def write_off_stock(ctx: Ctx, state: CartState) -> None:
    ids = sorted({line.product_id for line in state.lines})
    wanted: dict[str, int] = {}
    for line in state.lines:
        wanted[line.product_id] = wanted.get(line.product_id, 0) + line.quantity
    snapshot = {
        r["id"]: r for r in ctx.all("SELECT id, stock, version FROM products WHERE id = ANY(:ids)", ids=ids)
    }
    for pid in ids:
        if snapshot[pid]["stock"] < wanted[pid]:
            raise ApiError(409, "OUT_OF_STOCK", "out_of_stock", product_id=pid)
    _warehouse_confirm(ctx)
    for pid in ids:
        if ctx.rules.on("77bf6a26"):
            seen = snapshot[pid]
            version = ctx.q(
                "UPDATE products SET stock = :v, version = version + 1 WHERE id = :id RETURNING version",
                v=seen["stock"] - wanted[pid], id=pid,
            ).scalar_one()
            if version != seen["version"] + 1:
                ctx.rules.hit("77bf6a26")
            continue
        res = ctx.q(
            "UPDATE products SET stock = stock - :q, version = version + 1 WHERE id = :id AND stock >= :q",
            q=wanted[pid], id=pid,
        )
        if res.rowcount == 0:
            raise ApiError(409, "OUT_OF_STOCK", "out_of_stock", product_id=pid)


def _contact_email(ctx: Ctx, email: str) -> str:
    if "+" in email.split("@", 1)[0] and ctx.rules.on("38bc67a8"):
        ctx.rules.hit("38bc67a8")
        return re.sub(r"\+[^@]*@", "@", email, count=1)
    return email


def _meets_minimum(ctx: Ctx, state: CartState) -> bool:
    amount = state.total
    if ctx.rules.on("bb1093da") and state.promo_discount > 0:
        before = state.subtotal
        if (before >= MIN_ORDER_AMOUNT) != (amount >= MIN_ORDER_AMOUNT):
            ctx.rules.hit("bb1093da")
        amount = before
    if ctx.rules.on("b7e8e258") and amount == MIN_ORDER_AMOUNT:
        if state.total >= MIN_ORDER_AMOUNT:
            ctx.rules.hit("b7e8e258")
        return False
    return amount >= MIN_ORDER_AMOUNT


def _points_limit(ctx: Ctx, goods_total: Decimal, delivery_price: Decimal, requested: int) -> int:
    limit = floor_int(goods_total * LOYALTY_SHARE)
    if ctx.rules.on("b645e5e8"):
        wider = floor_int((goods_total + delivery_price) * LOYALTY_SHARE)
        if limit < requested <= wider:
            ctx.rules.hit("b645e5e8")
        return wider
    return limit


def create_order(ctx: Ctx, data: dict[str, Any]) -> dict[str, Any]:
    caller = ctx.caller
    points = data.get("loyalty_points") or 0
    if caller.is_user:
        email, name = caller.email, data.get("name")
    else:
        email, name = data.get("email"), data.get("name")
        if not email or not name:
            missing = [f for f in ("email", "name") if not data.get(f)]
            raise ApiError(
                422, "VALIDATION_ERROR", "guest_fields", details=[{"field": f, "issue": "missing"} for f in missing]
            )
        if not EMAIL_RE.match(email):
            raise ApiError(422, "VALIDATION_ERROR", "email_format", details=[{"field": "email", "issue": "format"}])
        if points > 0:
            raise ApiError(422, "LOYALTY_NOT_AVAILABLE", "loyalty_not_available")

    state = current_state(ctx)
    if not state.lines:
        raise ApiError(422, "CART_EMPTY", "cart_empty")
    if not _meets_minimum(ctx, state):
        raise ApiError(422, "MIN_ORDER_AMOUNT", "min_order_amount")

    option = data["delivery_option"]
    if option == "express":
        if not express_allowed(ctx, state):
            raise ApiError(422, "EXPRESS_NOT_AVAILABLE", "express_not_available")
        delivery_price = EXPRESS_PRICE
    else:
        delivery_price = standard_delivery_price(ctx, state.total)

    goods_total = state.total
    if points:
        limit = _points_limit(ctx, goods_total, delivery_price, points)
        if points > limit:
            raise ApiError(422, "LOYALTY_LIMIT_EXCEEDED", "loyalty_limit", limit=limit)
        balance = ctx.conn.exec_driver_sql(
            "SELECT loyalty_points FROM users WHERE id = %(u)s FOR UPDATE", {"u": caller.user_id}
        ).scalar_one()
        if points > balance:
            raise ApiError(422, "INSUFFICIENT_POINTS", "insufficient_points", balance=balance)

    write_off_stock(ctx, state)

    if not caller.is_user:
        email = _contact_email(ctx, email)
    total = goods_total + delivery_price - points
    cost_total = sum((line.cost_price * line.quantity for line in state.lines), Decimal("0"))
    order = ctx.one(
        "INSERT INTO orders (user_id, session_id, email, name, delivery_address, status, subtotal, promo_code,"
        " promo_discount, goods_total, delivery_option, delivery_price, points_spent, total, cost_total, created_at)"
        " VALUES (:u, :s, :e, :nm, :addr, 'new', :sub, :pc, :pd, :gt, :opt, :dp, :pts, :tot, :cost, :now)"
        " RETURNING *",
        u=caller.user_id, s=caller.session_id, e=email, nm=name, addr=data["delivery_address"],
        sub=state.subtotal, pc=state.promo_code if state.promo_discount > 0 else None, pd=state.promo_discount,
        gt=goods_total, opt=option, dp=delivery_price, pts=points, tot=total, cost=cost_total, now=ctx.now,
    )
    assert order is not None
    for line in state.lines:
        ctx.q(
            "INSERT INTO order_items (order_id, product_id, title, quantity, price, line_total, discounted)"
            " VALUES (:o, :p, :t, :q, :pr, :lt, :d)",
            o=order["id"], p=line.product_id, t=line.title, q=line.quantity, pr=line.price, lt=line.total,
            d=line.discounted,
        )
    if points:
        add_loyalty(ctx, caller.user_id, -points, "spent", order["id"])  # type: ignore[arg-type]
    ctx.q("DELETE FROM cart_items WHERE cart_id = :c", c=state.cart_id)
    ctx.q("UPDATE carts SET promo_code = NULL WHERE id = :c", c=state.cart_id)
    notify(ctx, order, "new")
    return order_view(ctx, order)


# ---------- after checkout ------------------------------------------------

def _refund_payments(ctx: Ctx, order: dict[str, Any]) -> Decimal:
    payments = ctx.all(
        "SELECT * FROM payments WHERE order_id = :o AND status IN ('succeeded', 'pending')", o=order["id"]
    )
    refunded = Decimal("0")
    for p in payments:
        ctx.q(
            "UPDATE payments SET status = 'refunded', refund_due_days = :d WHERE id = :id",
            d=3 if p["method"] == "sbp" else 5, id=p["id"],
        )
        if p["status"] == "succeeded":
            refunded += p["amount"]
    return refunded


def _reverse_points(ctx: Ctx, order: dict[str, Any], *, return_spent: bool) -> None:
    if order["user_id"] is None:
        return
    if return_spent and order["points_spent"]:
        add_loyalty(ctx, order["user_id"], order["points_spent"], "spent_returned", order["id"])
    if order["points_earned"]:
        add_loyalty(ctx, order["user_id"], -order["points_earned"], "earned_reversed", order["id"])


def cancel_order(ctx: Ctx, order_id: str) -> dict[str, Any]:
    order = load_order(ctx, order_id, lock=True)
    status = order["status"]
    if status in ("cancelled", "returned"):
        raise ApiError(409, "ORDER_NOT_CANCELLABLE", "order_not_cancellable")
    if status not in CANCELLABLE:
        if status == "handed_to_delivery" and ctx.rules.on("299d094b"):
            ctx.rules.hit("299d094b")
        else:
            raise ApiError(409, "ORDER_ALREADY_SHIPPED", "order_already_shipped")
    for item in ctx.all("SELECT product_id, quantity FROM order_items WHERE order_id = :o", o=order["id"]):
        ctx.q(
            "UPDATE products SET stock = stock + :q, version = version + 1 WHERE id = :p",
            q=item["quantity"], p=item["product_id"],
        )
    _refund_payments(ctx, order)
    _reverse_points(ctx, order, return_spent=True)
    order = set_status(ctx, order, "cancelled")
    return order_view(ctx, order)


def create_return(ctx: Ctx, order_id: str, reason: str | None) -> dict[str, Any]:
    order = load_order(ctx, order_id, lock=True)
    if order["status"] != "delivered" or order["delivered_at"] is None:
        raise ApiError(409, "RETURN_NOT_ALLOWED", "return_not_allowed")
    if ctx.now > order["delivered_at"] + RETURN_PERIOD:
        raise ApiError(409, "RETURN_PERIOD_EXPIRED", "return_period_expired")
    _refund_payments(ctx, order)
    _reverse_points(ctx, order, return_spent=False)
    ret = ctx.one(
        "INSERT INTO returns (order_id, reason, refund_amount, created_at) VALUES (:o, :r, :a, :n) RETURNING *",
        o=order["id"], r=reason, a=order["total"], n=ctx.now,
    )
    set_status(ctx, order, "returned")
    assert ret is not None
    return {
        "id": str(ret["id"]),
        "order_id": str(order["id"]),
        "status": "accepted",
        "refund_amount": money(ret["refund_amount"]),
        "reason": ret["reason"],
        "created_at": ret["created_at"].isoformat(),
    }


def advance_to(ctx: Ctx, order: dict[str, Any], target: str) -> dict[str, Any]:
    """Test hook: walk the order forward through the status machine, one transition at a time."""
    if order["status"] == "awaiting_payment_confirmation":
        from .payments import confirm_pending

        order = confirm_pending(ctx, order)
    if order["status"] not in FLOW or target not in FLOW:
        raise ApiError(409, "ORDER_NOT_PAYABLE", "order_not_payable")
    cur, dst = FLOW.index(order["status"]), FLOW.index(target)
    for status in FLOW[cur + 1 : dst + 1]:
        order = set_status(ctx, order, status)
        if status == "paid":
            order = accrue_points(ctx, order)
    return order
