"""Product API v2.9.1 (see product-docs/openapi.yaml)."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr, ValidationError

from ..core import tx
from ..errors import ApiError, request_lang, validation_error
from ..security import resolve_caller
from ..services import accounts, cart, catalog, orders, payments

router = APIRouter()


class Strict(BaseModel):
    model_config = ConfigDict(strict=True)


class RegisterIn(Strict):
    email: StrictStr
    password: StrictStr
    phone: StrictStr | None = None


class ConfirmIn(Strict):
    token: StrictStr


class LoginIn(Strict):
    email: StrictStr
    password: StrictStr


class ProfileIn(Strict):
    phone: StrictStr | None = None
    push_notifications: StrictBool | None = None


class CartItemIn(Strict):
    product_id: StrictStr
    quantity: StrictInt | StrictStr


class PromoIn(Strict):
    code: StrictStr


class OrderIn(Strict):
    delivery_option: Literal["standard", "express"]
    delivery_address: Annotated[StrictStr, Field(min_length=5, max_length=300)]
    email: StrictStr | None = None
    name: Annotated[StrictStr, Field(min_length=1, max_length=100)] | None = None
    loyalty_points: Annotated[StrictInt, Field(ge=0)] | None = None


class ReturnIn(Strict):
    reason: Annotated[StrictStr, Field(max_length=500)] | None = None


class PaymentIn(Strict):
    order_id: StrictStr
    method: Literal["card", "sbp"]
    idempotency_key: Annotated[StrictStr, Field(min_length=1, max_length=64)] | None = None


# ---------- auth & profile --------------------------------------------------

@router.post("/auth/register", status_code=201)
def register(request: Request, body: RegisterIn):
    with tx(request) as ctx:
        return accounts.register(ctx, body.email, body.password, body.phone)


@router.post("/auth/confirm")
def confirm(request: Request, body: ConfirmIn):
    with tx(request) as ctx:
        return accounts.confirm(ctx, body.token)


@router.post("/auth/login")
def login(request: Request, body: LoginIn):
    with tx(request) as ctx:
        return accounts.login(ctx, body.email, body.password, request.headers.get("x-session-id"))


@router.get("/me")
def get_me(request: Request):
    with tx(request) as ctx:
        resolve_caller(ctx, user_only=True)
        return accounts.profile(ctx)


@router.patch("/me")
def patch_me(request: Request, body: ProfileIn):
    with tx(request) as ctx:
        resolve_caller(ctx, user_only=True)
        return accounts.update_profile(ctx, body.model_dump(exclude_unset=True))


@router.get("/me/loyalty")
def get_loyalty(request: Request):
    with tx(request) as ctx:
        resolve_caller(ctx, user_only=True)
        return accounts.loyalty(ctx)


# ---------- catalog ---------------------------------------------------------

@router.get("/catalog/products")
def list_products(request: Request, query: str | None = None, page: Annotated[int, Query()] = 1):
    with tx(request) as ctx:
        return catalog.list_products(ctx, query, page)


@router.get("/catalog/products/{product_id}")
def get_product(request: Request, product_id: str):
    with tx(request) as ctx:
        return catalog.get_product(ctx, product_id)


# ---------- cart ------------------------------------------------------------

@router.get("/cart")
def get_cart(request: Request):
    with tx(request) as ctx:
        resolve_caller(ctx)
        return cart.current_state(ctx).view()


@router.post("/cart/items")
def add_cart_item(request: Request, body: CartItemIn):
    quantity = body.quantity
    with tx(request) as ctx:
        resolve_caller(ctx)
        if isinstance(quantity, str):
            if not ctx.rules.on("41a886bd"):
                raise ApiError(
                    422, "VALIDATION_ERROR", "quantity_range", details=[{"field": "quantity", "issue": "int_type"}]
                )
            ctx.rules.hit("41a886bd")
        return cart.add_item(ctx, body.product_id, quantity).view()


@router.delete("/cart/items/{item_id}", status_code=204)
def delete_cart_item(request: Request, item_id: str):
    with tx(request) as ctx:
        resolve_caller(ctx)
        cart.remove_item(ctx, item_id)
    return Response(status_code=204)


@router.post("/cart/promo")
def apply_promo(request: Request, body: PromoIn):
    with tx(request) as ctx:
        resolve_caller(ctx)
        return cart.apply_promo(ctx, body.code).view()


# ---------- delivery --------------------------------------------------------

@router.get("/delivery/options")
def delivery_options(request: Request):
    with tx(request) as ctx:
        caller = resolve_caller(ctx, required=False)
        state = cart.current_state(ctx) if (caller.is_user or caller.session_id) else None
        return orders.delivery_options(ctx, state)


# ---------- orders ----------------------------------------------------------

@router.post("/orders", status_code=201)
def create_order(request: Request, body: OrderIn):
    with tx(request) as ctx:
        resolve_caller(ctx)
        return orders.create_order(ctx, body.model_dump())


@router.get("/orders")
def list_orders(request: Request):
    with tx(request) as ctx:
        resolve_caller(ctx, user_only=True)
        return orders.list_orders(ctx)


@router.get("/orders/{order_id}")
def get_order(request: Request, order_id: str):
    with tx(request) as ctx:
        resolve_caller(ctx)
        return orders.order_view(ctx, orders.load_order(ctx, order_id, viewing=True))


@router.post("/orders/{order_id}/cancel")
def cancel_order(request: Request, order_id: str):
    with tx(request) as ctx:
        resolve_caller(ctx)
        return orders.cancel_order(ctx, order_id)


@router.post("/orders/{order_id}/returns", status_code=201)
def create_return(request: Request, order_id: str, body: ReturnIn | None = None):
    with tx(request) as ctx:
        resolve_caller(ctx)
        return orders.create_return(ctx, order_id, body.reason if body else None)


# ---------- payments --------------------------------------------------------

@router.post("/payments")
async def create_payment(request: Request):
    lang = request_lang(request)
    try:
        raw = await request.json()
    except ValueError:
        raw = None
    try:
        body = PaymentIn.model_validate(raw)
    except ValidationError as exc:
        shop = request.app.state.shop
        if shop.rules.on("8b697863") and lang != "en":
            shop.rules.hit("8b697863")
            lang = "en"
        raise validation_error(exc.errors(), lang=lang) from None
    from starlette.concurrency import run_in_threadpool

    return await run_in_threadpool(_pay, request, body)


def _pay(request: Request, body: PaymentIn):
    with tx(request) as ctx:
        resolve_caller(ctx)
        return payments.pay(ctx, body.order_id, body.method, body.idempotency_key)
