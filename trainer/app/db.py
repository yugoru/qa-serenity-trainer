"""Engine factory and plain-SQL migrations, one Postgres schema per shop instance."""

from __future__ import annotations

import re
from pathlib import Path

from sqlalchemy import Engine, create_engine, text

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_SCHEMA_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def make_engine(url: str, schema: str) -> Engine:
    if not _SCHEMA_RE.match(schema):
        raise ValueError(f"bad schema name {schema!r}")
    return create_engine(
        url,
        pool_size=20,
        max_overflow=20,
        pool_pre_ping=True,
        connect_args={"options": f"-csearch_path={schema}"},
    )


def migrate(engine: Engine, schema: str, migrations_dir: Path = MIGRATIONS_DIR) -> list[str]:
    """Apply pending migrations; safe to call from several processes at once."""
    applied_now: list[str] = []
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('serenity-migrate'))"))
        conn.exec_driver_sql(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
        conn.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
        conn.exec_driver_sql(
            "CREATE TABLE IF NOT EXISTS schema_version (name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        done = {r[0] for r in conn.execute(text("SELECT name FROM schema_version"))}
        for path in sorted(migrations_dir.glob("*.sql")):
            if path.name in done:
                continue
            conn.exec_driver_sql(path.read_text(encoding="utf-8"))
            conn.execute(text("INSERT INTO schema_version (name) VALUES (:n)"), {"n": path.name})
            applied_now.append(path.name)
    return applied_now


DATA_TABLES = (
    "trace_events",
    "outbox",
    "loyalty_tx",
    "returns",
    "payments",
    "order_items",
    "orders",
    "cart_items",
    "carts",
    "auth_tokens",
    "users",
    "promo_codes",
    "reviews",
    "products",
    "sys_state",
)


def truncate_all(conn) -> None:
    conn.exec_driver_sql("TRUNCATE " + ", ".join(DATA_TABLES) + " RESTART IDENTITY CASCADE")
