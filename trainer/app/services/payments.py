"""Payments through the SeverPay gateway emulator (BR-9, BR-10, BR-11)."""

from __future__ import annotations

from typing import Any

from ..core import Ctx
from ..errors import ApiError
from .orders import accrue_points, load_order, payment_view, set_status


class GatewayTimeout(Exception):
    pass


def gateway_charge(ctx: Ctx, method: str, amount) -> str:
    """Deterministic emulator: always approves, unless a timeout was scheduled via the test API."""
    armed = ctx.conn.exec_driver_sql(
        "UPDATE sys_state SET gateway_timeouts = gateway_timeouts - 1 WHERE id = 1 AND gateway_timeouts > 0"
        " RETURNING gateway_timeouts"
    ).first()
    if armed is not None:
        raise GatewayTimeout()
    return "succeeded"


def _insert_payment(ctx: Ctx, order: dict[str, Any], method: str, key: str | None, status: str) -> dict[str, Any]:
    row = ctx.one(
        "INSERT INTO payments (order_id, method, amount, status, idempotency_key, created_at)"
        " VALUES (:o, :m, :a, :s, :k, :n) RETURNING *",
        o=order["id"], m=method, a=order["total"], s=status, k=key, n=ctx.now,
    )
    assert row is not None
    return row


def pay(ctx: Ctx, order_id: str, method: str, key: str | None) -> dict[str, Any]:
    order = load_order(ctx, order_id, lock=True)
    if order["status"] in ("cancelled", "returned"):
        raise ApiError(409, "ORDER_NOT_PAYABLE", "order_not_payable")
    if order["status"] == "awaiting_payment_confirmation":
        raise ApiError(409, "PAYMENT_PENDING", "payment_pending")

    done = ctx.all("SELECT * FROM payments WHERE order_id = :o AND status = 'succeeded' ORDER BY id", o=order["id"])
    if done:
        same_key = next((p for p in done if key is not None and p["idempotency_key"] == key), None)
        repeat_charge = False
        if key is None and ctx.rules.on("39575172"):
            repeat_charge = True
            ctx.rules.hit("39575172")
        elif key is not None and method == "sbp" and ctx.rules.on("8e75c263"):
            repeat_charge = True
            ctx.rules.hit("8e75c263")
        if not repeat_charge:
            return payment_view(same_key or done[0])
        gateway_charge(ctx, method, order["total"])
        return payment_view(_insert_payment(ctx, order, method, key, "succeeded"))

    if order["status"] != "new":
        raise ApiError(409, "ORDER_NOT_PAYABLE", "order_not_payable")
    try:
        gateway_charge(ctx, method, order["total"])
    except GatewayTimeout:
        _insert_payment(ctx, order, method, key, "pending")
        set_status(ctx, order, "awaiting_payment_confirmation")
        raise ApiError(504, "PAYMENT_TIMEOUT", "payment_timeout", commit=True)
    payment = _insert_payment(ctx, order, method, key, "succeeded")
    order = set_status(ctx, order, "paid")
    accrue_points(ctx, order)
    return payment_view(payment)


def confirm_pending(ctx: Ctx, order: dict[str, Any]) -> dict[str, Any]:
    """Gateway finally confirmed a payment that had timed out (driven by the test API)."""
    ctx.q("UPDATE payments SET status = 'succeeded' WHERE order_id = :o AND status = 'pending'", o=order["id"])
    order = set_status(ctx, order, "paid")
    return accrue_points(ctx, order)
