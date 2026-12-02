"""API errors in the {"error": {"code", "message"}} format, ru by default, en on request (BR-26)."""

from __future__ import annotations

from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse

MESSAGES: dict[str, tuple[str, str]] = {
    # key: (ru, en)
    "validation": ("Некорректные данные запроса", "Request validation failed"),
    "password_rules": (
        "Пароль должен быть не короче 8 символов и содержать хотя бы одну цифру и одну букву",
        "Password must be at least 8 characters long and contain at least one digit and one letter",
    ),
    "password_too_long": ("Пароль не должен быть длиннее 128 символов", "Password must not exceed 128 characters"),
    "email_format": ("Некорректный адрес электронной почты", "Invalid email address"),
    "quantity_range": ("Количество должно быть целым числом от 1 до 99", "Quantity must be an integer from 1 to 99"),
    "guest_fields": (
        "Для гостевого заказа нужны email, name и delivery_address",
        "Guest orders require email, name and delivery_address",
    ),
    "page_range": ("Номер страницы должен быть не меньше 1", "Page number must be 1 or greater"),
    "unauthorized": ("Требуется авторизация или X-Session-Id", "Authorization or X-Session-Id is required"),
    "bad_token": ("Токен доступа недействителен", "Access token is invalid"),
    "bad_session": (
        "X-Session-Id должен состоять из 8-64 символов: латиница, цифры, дефис",
        "X-Session-Id must be 8-64 characters: latin letters, digits, hyphen",
    ),
    "forbidden": ("Нет доступа к этому ресурсу", "Access to this resource is forbidden"),
    "not_found": ("Не найдено", "Not found"),
    "product_not_found": ("Товар не найден", "Product not found"),
    "order_not_found": ("Заказ не найден", "Order not found"),
    "cart_item_not_found": ("Позиция корзины не найдена", "Cart item not found"),
    "invalid_credentials": ("Неверная почта или пароль", "Invalid email or password"),
    "account_locked": (
        "Учётная запись заблокирована на 15 минут после 5 неудачных попыток входа",
        "Account is locked for 15 minutes after 5 failed login attempts",
    ),
    "account_not_confirmed": ("Учётная запись не подтверждена", "Account is not confirmed"),
    "confirmation_invalid": (
        "Ссылка подтверждения недействительна или истекла",
        "Confirmation link is invalid or expired",
    ),
    "email_taken": ("Эта почта уже зарегистрирована", "This email is already registered"),
    "out_of_stock": ("Товара {product_id} нет в нужном количестве", "Product {product_id} is out of stock"),
    "cart_empty": ("Корзина пуста", "Cart is empty"),
    "min_order_amount": (
        "Минимальная сумма заказа - 700 рублей без учёта доставки",
        "Minimum order amount is 700 RUB excluding delivery",
    ),
    "promo_invalid": ("Промокод недействителен", "Promo code is invalid"),
    "promo_not_applicable": (
        "Промокод не применяется к товарам со скидкой",
        "Promo code does not apply to discounted items",
    ),
    "express_not_available": (
        "Ускоренная доставка недоступна для крупногабаритных товаров",
        "Express delivery is not available for bulky items",
    ),
    "loyalty_not_available": (
        "Баллы лояльности недоступны для гостевого заказа",
        "Loyalty points are not available for guest orders",
    ),
    "loyalty_limit": (
        "Баллами можно оплатить не более 30% суммы заказа (не более {limit})",
        "Loyalty points may cover at most 30% of the order amount (at most {limit})",
    ),
    "insufficient_points": ("Недостаточно баллов: на счёте {balance}", "Not enough points: balance is {balance}"),
    "order_already_shipped": (
        "Заказ уже передан в доставку, отмена невозможна",
        "Order has already been handed to delivery and cannot be cancelled",
    ),
    "order_not_cancellable": ("Заказ уже отменён или возвращён", "Order is already cancelled or returned"),
    "order_not_payable": ("Заказ нельзя оплатить", "Order cannot be paid"),
    "payment_pending": (
        "Предыдущая оплата ожидает подтверждения платёжного шлюза",
        "Previous payment is awaiting gateway confirmation",
    ),
    "payment_timeout": (
        "Платёжный шлюз не ответил за 30 секунд, заказ ожидает подтверждения оплаты",
        "Payment gateway did not respond within 30 seconds; the order is awaiting payment confirmation",
    ),
    "return_not_allowed": ("Возврат возможен только для полученного заказа", "Only delivered orders can be returned"),
    "return_period_expired": (
        "Срок возврата 30 дней с момента получения истёк",
        "The 30-day return period has expired",
    ),
    "internal": ("Внутренняя ошибка сервера", "Internal server error"),
}


def request_lang(request: Request) -> str:
    """Pick ru or en from Accept-Language, honouring q-values. ru is the default."""
    header = request.headers.get("accept-language", "")
    best, best_q = "ru", 0.0
    for item in header.split(","):
        parts = item.strip().split(";")
        tag = parts[0].strip().lower()
        q = 1.0
        for p in parts[1:]:
            p = p.strip()
            if p.startswith("q="):
                try:
                    q = float(p[2:])
                except ValueError:
                    q = 0.0
        lang = "en" if tag.startswith("en") else "ru" if tag.startswith("ru") else None
        if lang and q > best_q:
            best, best_q = lang, q
    return best


def message(key: str, lang: str, **params: Any) -> str:
    ru, en = MESSAGES[key]
    template = en if lang == "en" else ru
    return template.format(**params) if params else template


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        key: str,
        details: list[dict[str, str]] | None = None,
        lang: str | None = None,
        commit: bool = False,
        **params: Any,
    ) -> None:
        super().__init__(code)
        self.commit = commit  # keep the transaction's changes even though the request fails
        self.status = status
        self.code = code
        self.key = key
        self.details = details
        self.lang = lang
        self.params = params


def error_body(code: str, msg: str, details: list[dict[str, str]] | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"code": code, "message": msg}
    if details:
        body["details"] = details
    return {"error": body}


def error_response(request: Request, err: ApiError) -> JSONResponse:
    lang = err.lang or request_lang(request)
    return JSONResponse(
        status_code=err.status,
        content=error_body(err.code, message(err.key, lang, **err.params), err.details),
    )


def validation_details(errors: list[dict[str, Any]]) -> list[dict[str, str]]:
    details = []
    for e in errors:
        loc = [str(p) for p in e.get("loc", ()) if p not in ("body", "query", "path", "header")]
        details.append({"field": ".".join(loc) or "body", "issue": str(e.get("type", "invalid"))})
    return details


def validation_error(errors: list[dict[str, Any]], key: str = "validation", lang: str | None = None) -> ApiError:
    return ApiError(422, "VALIDATION_ERROR", key, details=validation_details(errors), lang=lang)


# Shorthands
def not_found(key: str = "not_found") -> ApiError:
    return ApiError(404, "NOT_FOUND", key)


def forbidden() -> ApiError:
    return ApiError(403, "FORBIDDEN", "forbidden")
