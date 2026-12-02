"""Registration, confirmation, login with lockout, profile, loyalty (BR-1..BR-5, BR-19)."""

from __future__ import annotations

import secrets
from datetime import timedelta
from typing import Any

from ..core import Ctx
from ..errors import ApiError
from ..security import SESSION_RE, hash_password, new_token, verify_password
from .cart import merge_on_login
from .orders import EMAIL_RE

CONFIRMATION_WINDOW = timedelta(hours=24)
LOCK_AFTER = 5
LOCK_FOR = timedelta(minutes=15)
CONFIRM_URL = "https://serenity.example/confirm?token={token}"


def _sweep_unconfirmed(ctx: Ctx) -> None:
    ctx.q(
        "DELETE FROM users WHERE status = 'pending_confirmation' AND created_at < :limit",
        limit=ctx.now - CONFIRMATION_WINDOW,
    )


def _password_ok(ctx: Ctx, password: str) -> bool:
    has_digit = any(ch.isdigit() for ch in password)
    has_letter = any(ch.isalpha() for ch in password)
    ok = len(password) >= 8 and has_digit and has_letter
    if ok and len(password) == 8 and ctx.rules.on("636bfd55"):
        ctx.rules.hit("636bfd55")
        return False
    return ok


def account_view(user: dict[str, Any]) -> dict[str, Any]:
    return {"id": str(user["id"]), "email": user["email"], "phone": user["phone"], "status": user["status"]}


def register(ctx: Ctx, email: str, password: str, phone: str | None) -> dict[str, Any]:
    email = email.strip()
    if not EMAIL_RE.match(email):
        raise ApiError(422, "VALIDATION_ERROR", "email_format", details=[{"field": "email", "issue": "format"}])
    if len(password) > 128:
        raise ApiError(422, "VALIDATION_ERROR", "password_too_long", details=[{"field": "password", "issue": "too_long"}])
    if not _password_ok(ctx, password):
        raise ApiError(422, "VALIDATION_ERROR", "password_rules", details=[{"field": "password", "issue": "rules"}])
    _sweep_unconfirmed(ctx)
    if ctx.one("SELECT id FROM users WHERE lower(email) = lower(:e)", e=email):
        raise ApiError(409, "EMAIL_TAKEN", "email_taken")
    token = secrets.token_urlsafe(18)
    user = ctx.one(
        "INSERT INTO users (email, password_hash, phone, status, confirmation_token, created_at)"
        " VALUES (:e, :pw, :ph, 'pending_confirmation', :t, :n) RETURNING *",
        e=email, pw=hash_password(password), ph=phone, t=token, n=ctx.now,
    )
    assert user is not None
    ctx.q(
        "INSERT INTO outbox (channel, recipient, kind, subject, body, created_at)"
        " VALUES ('email', :r, 'account_confirmation', :s, :b, :n)",
        r=email, s="Подтвердите регистрацию в Serenity",
        b="Ссылка действует 24 часа: " + CONFIRM_URL.format(token=token), n=ctx.now,
    )
    return account_view(user)


def confirm(ctx: Ctx, token: str) -> dict[str, Any]:
    _sweep_unconfirmed(ctx)
    user = ctx.one(
        "UPDATE users SET status = 'active', confirmation_token = NULL"
        " WHERE confirmation_token = :t AND status = 'pending_confirmation' RETURNING *",
        t=token,
    )
    if not user:
        raise ApiError(400, "CONFIRMATION_INVALID", "confirmation_invalid")
    return account_view(user)


def login(ctx: Ctx, email: str, password: str, session_id: str | None) -> dict[str, Any]:
    _sweep_unconfirmed(ctx)
    user = ctx.one("SELECT * FROM users WHERE lower(email) = lower(:e) FOR UPDATE", e=email.strip())
    if not user:
        raise ApiError(401, "INVALID_CREDENTIALS", "invalid_credentials")
    if user["locked_until"] is not None:
        if ctx.now < user["locked_until"]:
            raise ApiError(423, "ACCOUNT_LOCKED", "account_locked")
        ctx.q("UPDATE users SET failed_attempts = 0, failure_streak = 0, locked_until = NULL WHERE id = :u", u=user["id"])
        user = {**user, "failed_attempts": 0, "failure_streak": 0, "locked_until": None}

    if not verify_password(password, user["password_hash"]):
        attempts, streak = user["failed_attempts"] + 1, user["failure_streak"] + 1
        locked_until = None
        if attempts >= LOCK_AFTER:
            locked_until = ctx.now + LOCK_FOR
            if streak < LOCK_AFTER:
                ctx.rules.hit("88dd9ef0")
        ctx.q(
            "UPDATE users SET failed_attempts = :a, failure_streak = :s, locked_until = :l WHERE id = :u",
            a=attempts, s=streak, l=locked_until, u=user["id"],
        )
        raise ApiError(401, "INVALID_CREDENTIALS", "invalid_credentials", commit=True)

    if user["status"] != "active":
        raise ApiError(403, "ACCOUNT_NOT_CONFIRMED", "account_not_confirmed")
    if ctx.rules.on("88dd9ef0"):
        ctx.q("UPDATE users SET failure_streak = 0 WHERE id = :u", u=user["id"])
    else:
        ctx.q("UPDATE users SET failed_attempts = 0, failure_streak = 0 WHERE id = :u", u=user["id"])
    token = new_token()
    ctx.q("INSERT INTO auth_tokens (token, user_id, created_at) VALUES (:t, :u, :n)", t=token, u=user["id"], n=ctx.now)
    if session_id and SESSION_RE.match(session_id):
        merge_on_login(ctx, user["id"], session_id)
    return {"access_token": token, "token_type": "bearer"}


def profile(ctx: Ctx) -> dict[str, Any]:
    u = ctx.one("SELECT * FROM users WHERE id = :u", u=ctx.caller.user_id)
    assert u is not None
    return {
        "id": str(u["id"]),
        "email": u["email"],
        "phone": u["phone"],
        "push_notifications": u["push_notifications"],
        "loyalty_points": u["loyalty_points"],
    }


def update_profile(ctx: Ctx, changes: dict[str, Any]) -> dict[str, Any]:
    if "phone" in changes:
        ctx.q("UPDATE users SET phone = :p WHERE id = :u", p=changes["phone"], u=ctx.caller.user_id)
    if "push_notifications" in changes:
        ctx.q(
            "UPDATE users SET push_notifications = :p WHERE id = :u", p=changes["push_notifications"], u=ctx.caller.user_id
        )
    return profile(ctx)


def loyalty(ctx: Ctx) -> dict[str, Any]:
    balance = ctx.conn.exec_driver_sql(
        "SELECT loyalty_points FROM users WHERE id = %(u)s", {"u": ctx.caller.user_id}
    ).scalar_one()
    txs = ctx.all("SELECT * FROM loyalty_tx WHERE user_id = :u ORDER BY id", u=ctx.caller.user_id)
    return {
        "balance": balance,
        "transactions": [
            {
                "delta": t["delta"],
                "reason": t["reason"],
                "order_id": str(t["order_id"]) if t["order_id"] is not None else None,
                "created_at": t["created_at"].isoformat(),
            }
            for t in txs
        ],
    }
