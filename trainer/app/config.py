"""Runtime settings read from the environment.

One process can host several isolated shop instances. Each instance has its
own Postgres schema, clock, payment gateway state and notification outbox.

SHOP_BUGS        on | off - profile of the primary instance (default: on)
SHOP_INSTANCES   optional list "name=on|off,..." - several instances in one
                 process; the first one is served at "/", the others under
                 "/instances/<name>/"
SHOP_DB_SCHEMA   schema of the primary instance (default: shop_<name>)
DATABASE_URL     SQLAlchemy URL of the Postgres database
TRAINER          1 (default) serves the task server at /trainer and the API docs at /docs
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

PROFILES = ("on", "off")
_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,30}$")


@dataclass(frozen=True)
class InstanceConfig:
    name: str
    profile: str
    schema: str


@dataclass(frozen=True)
class Settings:
    database_url: str
    instances: tuple[InstanceConfig, ...]
    test_api: bool
    instructor_key: str | None
    warehouse_latency_ms: int
    disabled_keys: frozenset[str]
    trainer: bool = True


def _profile(value: str, source: str) -> str:
    value = value.strip().lower()
    if value not in PROFILES:
        raise ValueError(f"{source}: expected one of {PROFILES}, got {value!r}")
    return value


def _parse_instances(raw: str, default_profile: str, schema_override: str | None) -> tuple[InstanceConfig, ...]:
    if not raw.strip():
        name = "main"
        return (InstanceConfig(name, default_profile, schema_override or f"shop_{name}"),)
    result: list[InstanceConfig] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        name, _, profile = part.partition("=")
        name = name.strip().lower()
        if not _NAME_RE.match(name):
            raise ValueError(f"SHOP_INSTANCES: bad instance name {name!r}")
        prof = _profile(profile or default_profile, "SHOP_INSTANCES")
        result.append(InstanceConfig(name, prof, f"shop_{name}"))
    if len({i.name for i in result}) != len(result):
        raise ValueError("SHOP_INSTANCES: duplicate instance names")
    if schema_override and result:
        result[0] = InstanceConfig(result[0].name, result[0].profile, schema_override)
    return tuple(result)


def load_settings() -> Settings:
    env = os.environ
    default_profile = _profile(env.get("SHOP_BUGS", "on"), "SHOP_BUGS")
    return Settings(
        database_url=env.get("DATABASE_URL", "postgresql+psycopg://serenity:serenity@localhost:5432/serenity"),
        instances=_parse_instances(env.get("SHOP_INSTANCES", ""), default_profile, env.get("SHOP_DB_SCHEMA") or None),
        test_api=env.get("TRAINER_TEST_API", "1").strip().lower() not in ("0", "false", "no", "off"),
        instructor_key=env.get("INSTRUCTOR_KEY") or None,
        warehouse_latency_ms=int(env.get("WAREHOUSE_LATENCY_MS", "200")),
        disabled_keys=frozenset(k.strip() for k in env.get("SHOP_VARIANTS_DISABLE", "").split(",") if k.strip()),
        trainer=env.get("TRAINER", "1").strip().lower() not in ("0", "false", "no", "off"),
    )
