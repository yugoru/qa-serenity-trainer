"""Catalog and showcase stock (BR-22: showcase availability refreshes every 5 minutes)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from ..core import Ctx
from ..errors import ApiError, not_found

PAGE_SIZE = 20
SHOWCASE_REFRESH = timedelta(minutes=5)


def money(value: Decimal | int | float) -> float:
    return float(Decimal(value).quantize(Decimal("0.01")))


def refresh_showcase(ctx: Ctx) -> None:
    synced = ctx.conn.exec_driver_sql("SELECT showcase_synced_at FROM sys_state WHERE id = 1").scalar()
    if synced is None or ctx.now - synced >= SHOWCASE_REFRESH:
        ctx.q("UPDATE products SET showcase_in_stock = stock > 0")
        ctx.q("UPDATE sys_state SET showcase_synced_at = :n WHERE id = 1", n=ctx.now)


def _price_fields(ctx: Ctx, row: dict[str, Any]) -> tuple[Any, Any]:
    price, discount = row["price"], row["discount_price"]
    if discount is not None and ctx.rules.on("67a40977"):
        return f"{price:.2f}", f"{discount:.2f}"
    return money(price), money(discount) if discount is not None else None


def product_view(ctx: Ctx, row: dict[str, Any]) -> dict[str, Any]:
    price, discount = _price_fields(ctx, row)
    return {
        "id": row["id"],
        "title": row["title"],
        "category": row["category"],
        "price": price,
        "discount_price": discount,
        "in_stock": row["showcase_in_stock"],
        "bulky": row["bulky"],
    }


def _note_formatting(ctx: Ctx, views: list[dict[str, Any]]) -> None:
    if any(isinstance(v["price"], str) for v in views):
        ctx.rules.hit("67a40977")


def list_products(ctx: Ctx, query: str | None, page: int) -> list[dict[str, Any]]:
    if page < 1:
        raise ApiError(422, "VALIDATION_ERROR", "page_range", details=[{"field": "page", "issue": "greater_than_equal"}])
    refresh_showcase(ctx)
    params: dict[str, Any] = {"lim": PAGE_SIZE, "off": (page - 1) * PAGE_SIZE}
    where = ""
    if query and query.strip():
        where = "WHERE title ILIKE :pat OR description ILIKE :pat"
        params["pat"] = f"%{query.strip()}%"
    rows = ctx.all(f"SELECT * FROM products {where} ORDER BY sort LIMIT :lim OFFSET :off", **params)
    views = [product_view(ctx, r) for r in rows]
    _note_formatting(ctx, views)
    return views


def get_product(ctx: Ctx, product_id: str) -> dict[str, Any]:
    refresh_showcase(ctx)
    row = ctx.one("SELECT * FROM products WHERE id = :id", id=product_id)
    if not row:
        raise not_found("product_not_found")
    view = product_view(ctx, row)
    _note_formatting(ctx, [view])
    reviews = ctx.all(
        "SELECT author, rating, body, created_at FROM reviews WHERE product_id = :id AND published ORDER BY id",
        id=product_id,
    )
    return {
        **{k: view[k] for k in ("id", "title", "category")},
        "description": row["description"],
        **{k: view[k] for k in ("price", "discount_price", "in_stock", "bulky")},
        "reviews": [
            {"author": r["author"], "rating": r["rating"], "text": r["body"], "published_at": r["created_at"].isoformat()}
            for r in reviews
        ],
    }
