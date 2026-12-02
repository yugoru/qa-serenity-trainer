"""Trainer endpoints - not part of the product API.

/trainer/test-api/*   test hooks (reset, clock, order status, outbox, gateway)
/trainer/internal/*   instructor diagnostics, needs X-Instructor-Key = $INSTRUCTOR_KEY
"""

from __future__ import annotations

import hmac
from datetime import timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ..core import clock_now, get_shop, tx
from ..errors import not_found
from ..seed import seed
from ..services import orders

test_api = APIRouter(prefix="/trainer/test-api")
internal = APIRouter(prefix="/trainer/internal")


class AdvanceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days: Annotated[int, Field(ge=0)] = 0
    hours: Annotated[int, Field(ge=0)] = 0
    minutes: Annotated[int, Field(ge=0)] = 0
    seconds: Annotated[int, Field(ge=0)] = 0


class StatusIn(BaseModel):
    status: Literal["paid", "handed_to_delivery", "delivering", "delivered"]


class TimeoutIn(BaseModel):
    count: Annotated[int, Field(ge=1, le=10)] = 1


@test_api.post("/reset")
def reset(request: Request):
    shop = get_shop(request)
    with shop.engine.begin() as conn:
        conn.exec_driver_sql("SELECT pg_advisory_xact_lock(hashtext('serenity-reset'))")
        conn.exec_driver_sql("LOCK TABLE products IN ACCESS EXCLUSIVE MODE")
        from datetime import UTC, datetime

        seed(conn, datetime.now(UTC))
    return {"status": "ok"}


@test_api.get("/clock")
def get_clock(request: Request):
    with tx(request) as ctx:
        offset = ctx.conn.exec_driver_sql("SELECT clock_offset_seconds FROM sys_state WHERE id = 1").scalar()
        return {"now": ctx.now.isoformat(), "offset_seconds": offset}


@test_api.post("/clock/advance")
def advance_clock(request: Request, body: AdvanceIn):
    delta = timedelta(days=body.days, hours=body.hours, minutes=body.minutes, seconds=body.seconds)
    with tx(request) as ctx:
        ctx.q(
            "UPDATE sys_state SET clock_offset_seconds = clock_offset_seconds + :d WHERE id = 1",
            d=int(delta.total_seconds()),
        )
        offset = ctx.conn.exec_driver_sql("SELECT clock_offset_seconds FROM sys_state WHERE id = 1").scalar()
        return {"now": clock_now(ctx.conn).isoformat(), "offset_seconds": offset}


@test_api.post("/orders/{order_id}/status")
def move_order(request: Request, order_id: str, body: StatusIn):
    with tx(request) as ctx:
        if not order_id.isdigit():
            raise not_found("order_not_found")
        order = ctx.one("SELECT * FROM orders WHERE id = :id FOR UPDATE", id=int(order_id))
        if not order:
            raise not_found("order_not_found")
        order = orders.advance_to(ctx, order, body.status)
        return orders.order_view(ctx, order)


@test_api.get("/outbox")
def outbox(request: Request, recipient: str | None = None, order_id: str | None = None):
    with tx(request) as ctx:
        sql = "SELECT * FROM outbox WHERE 1 = 1"
        params: dict = {}
        if recipient:
            sql += " AND recipient = :r"
            params["r"] = recipient
        if order_id:
            if not order_id.isdigit():
                return []
            sql += " AND order_id = :o"
            params["o"] = int(order_id)
        rows = ctx.all(sql + " ORDER BY id", **params)
        return [
            {
                "id": r["id"],
                "channel": r["channel"],
                "recipient": r["recipient"],
                "kind": r["kind"],
                "order_id": str(r["order_id"]) if r["order_id"] is not None else None,
                "order_status": r["order_status"],
                "subject": r["subject"],
                "body": r["body"],
                "created_at": r["created_at"].isoformat(),
            }
            for r in rows
        ]


@test_api.post("/gateway/timeout")
def gateway_timeout(request: Request, body: TimeoutIn | None = None):
    count = body.count if body else 1
    with tx(request) as ctx:
        ctx.q("UPDATE sys_state SET gateway_timeouts = gateway_timeouts + :c WHERE id = 1", c=count)
        pending = ctx.conn.exec_driver_sql("SELECT gateway_timeouts FROM sys_state WHERE id = 1").scalar()
        return {"pending_timeouts": pending}


def _check_key(request: Request) -> None:
    expected = get_shop(request).settings.instructor_key
    given = request.headers.get("x-instructor-key", "")
    if not expected or not hmac.compare_digest(expected, given):
        raise HTTPException(status_code=404)


@internal.get("/trace")
def read_trace(request: Request, since: int = 0):
    _check_key(request)
    shop = get_shop(request)
    events = shop.trace.read(since)
    return {
        "instance": shop.name,
        "profile": shop.config.profile,
        "events": [
            {"id": e["id"], "key": e["key"], "method": e["method"], "path": e["path"], "at": e["created_at"].isoformat()}
            for e in events
        ],
    }


@internal.delete("/trace")
def clear_trace(request: Request):
    _check_key(request)
    get_shop(request).trace.clear()
    return {"status": "ok"}
