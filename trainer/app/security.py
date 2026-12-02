"""Password hashing, access tokens and caller resolution."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets

from .core import Caller, Ctx
from .errors import ApiError

_ITERATIONS = 20_000
SESSION_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _ITERATIONS)
    return base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def verify_password(password: str, stored: str) -> bool:
    salt_b64, _, digest_b64 = stored.partition("$")
    salt = base64.b64decode(salt_b64)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _ITERATIONS)
    return hmac.compare_digest(digest, base64.b64decode(digest_b64))


def new_token() -> str:
    return secrets.token_urlsafe(24)


def resolve_caller(ctx: Ctx, *, required: bool = True, user_only: bool = False) -> Caller:
    """Bearer token wins; otherwise X-Session-Id identifies a guest session."""
    auth = ctx.request.headers.get("authorization")
    if auth:
        scheme, _, token = auth.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise ApiError(401, "UNAUTHORIZED", "bad_token")
        row = ctx.one(
            "SELECT u.id, u.email FROM auth_tokens t JOIN users u ON u.id = t.user_id WHERE t.token = :t",
            t=token.strip(),
        )
        if not row:
            raise ApiError(401, "UNAUTHORIZED", "bad_token")
        ctx.caller = Caller(user_id=row["id"], email=row["email"])
        return ctx.caller
    if not user_only:
        session = ctx.request.headers.get("x-session-id")
        if session is not None:
            if not SESSION_RE.match(session):
                raise ApiError(401, "UNAUTHORIZED", "bad_session")
            ctx.caller = Caller(session_id=session)
            return ctx.caller
    if required:
        raise ApiError(401, "UNAUTHORIZED", "unauthorized")
    return ctx.caller
