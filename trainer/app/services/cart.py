"""Carts: anonymous (X-Session-Id) and saved user carts, promo codes (BR-5, BR-12, BR-22)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from ..core import Ctx
from ..errors import ApiError, not_found
from .catalog import money

CENT = Decimal("0.01")


@dataclass
class Line:
    item_id: int
    product_id: str
    title: str
    quantity: int
    price: Decimal
    discounted: bool
    bulky: bool
    cost_price: Decimal

    @property
    def total(self) -> Decimal:
        return self.price * self.quantity


@dataclass
class CartState:
    cart_id: int | None
    lines: list[Line]
    promo_code: str | None
    subtotal: Decimal
    promo_discount: Decimal

    @property
    def total(self) -> Decimal:
        return self.subtotal - self.promo_discount

    @property
    def has_bulky(self) -> bool:
        return any(line.bulky for line in self.lines)

    def view(self) -> dict[str, Any]:
        return {
            "items": [
                {
                    "id": str(line.item_id),
                    "product_id": line.product_id,
                    "title": line.title,
                    "quantity": line.quantity,
                    "price": money(line.price),
                    "line_total": money(line.total),
                    "discounted": line.discounted,
                }
                for line in self.lines
            ],
            "subtotal": money(self.subtotal),
            "promo_code": self.promo_code,
            "promo_discount": money(self.promo_discount),
            "total": money(self.total),
        }


def find_cart(ctx: Ctx) -> dict[str, Any] | None:
    c = ctx.caller
    if c.is_user:
        return ctx.one("SELECT * FROM carts WHERE user_id = :u", u=c.user_id)
    return ctx.one("SELECT * FROM carts WHERE session_id = :s", s=c.session_id)


def get_or_create_cart(ctx: Ctx) -> dict[str, Any]:
    cart = find_cart(ctx)
    if cart:
        return cart
    c = ctx.caller
    if c.is_user:
        ctx.q("INSERT INTO carts (user_id) VALUES (:u) ON CONFLICT (user_id) DO NOTHING", u=c.user_id)
    else:
        ctx.q("INSERT INTO carts (session_id) VALUES (:s) ON CONFLICT (session_id) DO NOTHING", s=c.session_id)
    return find_cart(ctx)  # type: ignore[return-value]


def load_lines(ctx: Ctx, cart_id: int) -> list[Line]:
    rows = ctx.all(
        "SELECT ci.id, ci.product_id, ci.quantity, p.title, p.price, p.discount_price, p.bulky, p.cost_price"
        " FROM cart_items ci JOIN products p ON p.id = ci.product_id WHERE ci.cart_id = :c ORDER BY ci.id",
        c=cart_id,
    )
    return [
        Line(
            item_id=r["id"],
            product_id=r["product_id"],
            title=r["title"],
            quantity=r["quantity"],
            price=r["discount_price"] if r["discount_price"] is not None else r["price"],
            discounted=r["discount_price"] is not None,
            bulky=r["bulky"],
            cost_price=r["cost_price"],
        )
        for r in rows
    ]


def _discount(kind: str, value: Decimal, base: Decimal) -> Decimal:
    if base <= 0:
        return Decimal("0.00")
    if kind == "percent":
        return (base * value / 100).quantize(CENT, rounding=ROUND_HALF_UP)
    return min(value, base).quantize(CENT)


def promo_base(ctx: Ctx, lines: list[Line]) -> tuple[Decimal, Decimal]:
    """Returns (base used for the promo, base of regular-priced items)."""
    regular = sum((line.total for line in lines if not line.discounted), Decimal("0"))
    if ctx.rules.on("bcd845a1"):
        return sum((line.total for line in lines), Decimal("0")), regular
    return regular, regular


def compute(ctx: Ctx, cart: dict[str, Any] | None) -> CartState:
    if not cart:
        return CartState(None, [], None, Decimal("0.00"), Decimal("0.00"))
    lines = load_lines(ctx, cart["id"])
    subtotal = sum((line.total for line in lines), Decimal("0.00"))
    discount = Decimal("0.00")
    code = cart["promo_code"]
    if code:
        promo = ctx.one("SELECT * FROM promo_codes WHERE code = :c", c=code)
        if promo and promo["active"]:
            base, regular = promo_base(ctx, lines)
            discount = _discount(promo["kind"], promo["value"], base)
            if discount != _discount(promo["kind"], promo["value"], regular):
                ctx.rules.hit("bcd845a1")
    return CartState(cart["id"], lines, code, subtotal, discount)


def current_state(ctx: Ctx) -> CartState:
    return compute(ctx, find_cart(ctx))


def _check_stock(ctx: Ctx, product_id: str, wanted: int) -> None:
    stock = ctx.conn.exec_driver_sql("SELECT stock FROM products WHERE id = %(id)s", {"id": product_id}).scalar()
    if stock is None or stock < wanted:
        raise ApiError(409, "OUT_OF_STOCK", "out_of_stock", product_id=product_id)


def add_item(ctx: Ctx, product_id: str, quantity: Any) -> CartState:
    product = ctx.one("SELECT id FROM products WHERE id = :id", id=product_id)
    if not product:
        raise not_found("product_not_found")
    if quantity < 1 or quantity > 99:
        raise ApiError(422, "VALIDATION_ERROR", "quantity_range", details=[{"field": "quantity", "issue": "range"}])
    cart = get_or_create_cart(ctx)
    existing = ctx.one(
        "SELECT id, quantity FROM cart_items WHERE cart_id = :c AND product_id = :p", c=cart["id"], p=product_id
    )
    new_qty = quantity + (existing["quantity"] if existing else 0)
    if new_qty > 99:
        raise ApiError(422, "VALIDATION_ERROR", "quantity_range", details=[{"field": "quantity", "issue": "range"}])
    _check_stock(ctx, product_id, new_qty)
    if existing:
        ctx.q("UPDATE cart_items SET quantity = :q WHERE id = :id", q=new_qty, id=existing["id"])
    else:
        ctx.q("INSERT INTO cart_items (cart_id, product_id, quantity) VALUES (:c, :p, :q)", c=cart["id"], p=product_id, q=new_qty)
    return compute(ctx, cart)


def remove_item(ctx: Ctx, item_id: str) -> None:
    cart = find_cart(ctx)
    if not cart or not item_id.isdigit():
        raise not_found("cart_item_not_found")
    res = ctx.q("DELETE FROM cart_items WHERE id = :id AND cart_id = :c", id=int(item_id), c=cart["id"])
    if res.rowcount == 0:
        raise not_found("cart_item_not_found")


def apply_promo(ctx: Ctx, code: str) -> CartState:
    promo = ctx.one("SELECT * FROM promo_codes WHERE code = :c", c=code.strip().upper())
    if not promo or not promo["active"]:
        raise ApiError(422, "PROMO_INVALID", "promo_invalid")
    cart = get_or_create_cart(ctx)
    lines = load_lines(ctx, cart["id"])
    base, regular = promo_base(ctx, lines)
    if base <= 0:
        raise ApiError(422, "PROMO_NOT_APPLICABLE", "promo_not_applicable")
    if regular <= 0:
        ctx.rules.hit("bcd845a1")
    ctx.q("UPDATE carts SET promo_code = :p WHERE id = :id", p=promo["code"], id=cart["id"])
    return compute(ctx, ctx.one("SELECT * FROM carts WHERE id = :id", id=cart["id"]))


def merge_on_login(ctx: Ctx, user_id: int, session_id: str) -> None:
    """BR-5: anonymous cart joins the saved one; quantities of the same product are summed."""
    anon = ctx.one("SELECT * FROM carts WHERE session_id = :s", s=session_id)
    if not anon:
        return
    saved = ctx.one("SELECT * FROM carts WHERE user_id = :u", u=user_id)
    if not saved:
        ctx.q("UPDATE carts SET session_id = NULL, user_id = :u WHERE id = :id", u=user_id, id=anon["id"])
        return
    saved_items = {
        r["product_id"]: r for r in ctx.all("SELECT * FROM cart_items WHERE cart_id = :c", c=saved["id"])
    }
    for item in ctx.all("SELECT * FROM cart_items WHERE cart_id = :c ORDER BY id", c=anon["id"]):
        mine = saved_items.get(item["product_id"])
        if mine is None:
            ctx.q(
                "INSERT INTO cart_items (cart_id, product_id, quantity) VALUES (:c, :p, :q)",
                c=saved["id"], p=item["product_id"], q=item["quantity"],
            )
            continue
        quantity = min(mine["quantity"] + item["quantity"], 99)
        if ctx.rules.on("e99b7d01"):
            quantity = item["quantity"]
            ctx.rules.hit("e99b7d01")
        ctx.q("UPDATE cart_items SET quantity = :q WHERE id = :id", q=quantity, id=mine["id"])
    if not saved["promo_code"] and anon["promo_code"]:
        ctx.q("UPDATE carts SET promo_code = :p WHERE id = :id", p=anon["promo_code"], id=saved["id"])
    ctx.q("DELETE FROM carts WHERE id = :id", id=anon["id"])
