"""Per-instance runtime: database engine, clock, rule profile, request context."""

from __future__ import annotations

import contextvars
import logging
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Iterator

from fastapi import Request
from sqlalchemy import Connection, Engine, text

from .config import InstanceConfig, Settings
from .db import make_engine
from .errors import ApiError, request_lang

log = logging.getLogger("serenity")

current_request: contextvars.ContextVar[tuple[str, str] | None] = contextvars.ContextVar("current_request", default=None)


class Trace:
    """Append-only diagnostic log, written outside the request transaction."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def record(self, key: str) -> None:
        method, path = current_request.get() or (None, None)
        try:
            with self.engine.begin() as conn:
                conn.execute(
                    text("INSERT INTO trace_events (key, method, path) VALUES (:k, :m, :p)"),
                    {"k": key, "m": method, "p": path},
                )
        except Exception:  # diagnostics must never break a request
            log.exception("trace write failed")

    def read(self, since_id: int = 0) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                text("SELECT id, key, method, path, created_at FROM trace_events WHERE id > :s ORDER BY id"),
                {"s": since_id},
            ).mappings()
            return [dict(r) for r in rows]

    def clear(self) -> None:
        with self.engine.begin() as conn:
            conn.execute(text("TRUNCATE trace_events RESTART IDENTITY"))


class Rules:
    """Rule profile of an instance (SHOP_BUGS / SHOP_INSTANCES)."""

    def __init__(self, profile: str, disabled: frozenset[str], trace: Trace) -> None:
        self.profile = profile
        self.disabled = disabled
        self.trace = trace

    def on(self, key: str) -> bool:
        return self.profile == "on" and key not in self.disabled

    def hit(self, key: str) -> None:
        self.trace.record(key)


@dataclass
class Shop:
    config: InstanceConfig
    engine: Engine
    rules: Rules
    trace: Trace
    settings: Settings

    @property
    def name(self) -> str:
        return self.config.name


def build_shop(config: InstanceConfig, settings: Settings) -> Shop:
    engine = make_engine(settings.database_url, config.schema)
    trace = Trace(engine)
    return Shop(config, engine, Rules(config.profile, settings.disabled_keys, trace), trace, settings)


@dataclass
class Caller:
    user_id: int | None = None
    email: str | None = None
    session_id: str | None = None

    @property
    def is_user(self) -> bool:
        return self.user_id is not None


@dataclass
class Ctx:
    conn: Connection
    shop: Shop
    now: datetime
    lang: str
    request: Request
    caller: Caller = field(default_factory=Caller)

    @property
    def rules(self) -> Rules:
        return self.shop.rules

    def q(self, sql: str, **params: Any):
        return self.conn.execute(text(sql), params)

    def one(self, sql: str, **params: Any) -> dict[str, Any] | None:
        row = self.conn.execute(text(sql), params).mappings().first()
        return dict(row) if row else None

    def all(self, sql: str, **params: Any) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute(text(sql), params).mappings()]


def clock_now(conn: Connection) -> datetime:
    offset = conn.execute(text("SELECT clock_offset_seconds FROM sys_state WHERE id = 1")).scalar() or 0
    return datetime.now(UTC) + timedelta(seconds=int(offset))


def get_shop(request: Request) -> Shop:
    return request.app.state.shop


@contextmanager
def tx(request: Request) -> Iterator[Ctx]:
    shop = get_shop(request)
    with shop.engine.connect() as conn:
        trans = conn.begin()
        try:
            yield Ctx(conn=conn, shop=shop, now=clock_now(conn), lang=request_lang(request), request=request)
        except ApiError as err:
            trans.commit() if err.commit else trans.rollback()
            raise
        except BaseException:
            trans.rollback()
            raise
        else:
            trans.commit()
