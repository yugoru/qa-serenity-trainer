"""Trainer storage (schema "trainer"): students, credited items, best scores, submissions."""

from __future__ import annotations

import json
import secrets
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, text

from ..db import make_engine, migrate

SCHEMA = "trainer"
MIGRATIONS = Path(__file__).parent / "migrations"


class Store:
    def __init__(self, database_url: str) -> None:
        self.engine: Engine = make_engine(database_url, SCHEMA)
        migrate(self.engine, SCHEMA, MIGRATIONS)

    def create_student(self, nickname: str) -> str:
        token = "st-" + secrets.token_urlsafe(18)
        with self.engine.begin() as c:
            c.execute(text("INSERT INTO students (token, nickname) VALUES (:t, :n)"), {"t": token, "n": nickname})
        return token

    def student(self, token: str) -> dict[str, Any] | None:
        with self.engine.connect() as c:
            row = c.execute(text("SELECT token, nickname, created_at FROM students WHERE token = :t"),
                            {"t": token}).mappings().first()
            return dict(row) if row else None

    def credit(self, token: str, task: str, items: list[str]) -> list[str]:
        """Store credited items; returns the ones that are new."""
        new: list[str] = []
        with self.engine.begin() as c:
            for item in items:
                res = c.execute(
                    text("INSERT INTO credits (token, task, item) VALUES (:t, :k, :i) ON CONFLICT DO NOTHING"),
                    {"t": token, "k": task, "i": item},
                )
                if res.rowcount:
                    new.append(item)
        return new

    def credited(self, token: str) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        with self.engine.connect() as c:
            for row in c.execute(text("SELECT task, item FROM credits WHERE token = :t ORDER BY credited_at"),
                                 {"t": token}):
                out.setdefault(row.task, []).append(row.item)
        return out

    def save_score(self, token: str, task: str, score: dict[str, Any], better) -> dict[str, Any]:
        """Keep the best score according to better(new, old) -> bool; returns the stored best."""
        with self.engine.begin() as c:
            row = c.execute(text("SELECT best FROM scores WHERE token = :t AND task = :k FOR UPDATE"),
                            {"t": token, "k": task}).first()
            if row is None:
                c.execute(text("INSERT INTO scores (token, task, best) VALUES (:t, :k, CAST(:b AS jsonb))"),
                          {"t": token, "k": task, "b": json.dumps(score)})
                return score
            old = row.best
            if better(score, old):
                c.execute(text("UPDATE scores SET best = CAST(:b AS jsonb), updated_at = now() WHERE token = :t AND task = :k"),
                          {"t": token, "k": task, "b": json.dumps(score)})
                return score
            return old

    def scores(self, token: str) -> dict[str, dict[str, Any]]:
        with self.engine.connect() as c:
            return {r.task: r.best for r in c.execute(text("SELECT task, best FROM scores WHERE token = :t"),
                                                       {"t": token})}

    def add_issue(self, token: str, body: dict[str, Any]) -> dict[str, Any]:
        with self.engine.begin() as c:
            row = c.execute(text("INSERT INTO issues (token, body) VALUES (:t, CAST(:b AS jsonb)) RETURNING n, created_at"),
                            {"t": token, "b": json.dumps(body, ensure_ascii=False)}).first()
        return {"id": f"SRN-{row.n}", **body, "created_at": row.created_at.isoformat()}

    def issues(self, token: str) -> list[dict[str, Any]]:
        with self.engine.connect() as c:
            rows = c.execute(text("SELECT n, body, created_at FROM issues WHERE token = :t ORDER BY n"), {"t": token})
            return [{"id": f"SRN-{r.n}", **r.body, "created_at": r.created_at.isoformat()} for r in rows]

    def log_submission(self, token: str, task: str, result: dict[str, Any]) -> None:
        with self.engine.begin() as c:
            c.execute(text("INSERT INTO submissions (token, task, result) VALUES (:t, :k, CAST(:r AS jsonb))"),
                      {"t": token, "k": task, "r": json.dumps(result, ensure_ascii=False, default=str)})


class RateLimiter:
    """Sliding window per (token, bucket)."""

    def __init__(self) -> None:
        self._hits: dict[tuple[str, str], deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, token: str, bucket: str, limit: int, window: float = 60.0) -> float:
        """Returns 0 if allowed, otherwise seconds to wait."""
        now = time.monotonic()
        with self._lock:
            q = self._hits.setdefault((token, bucket), deque())
            while q and now - q[0] > window:
                q.popleft()
            if len(q) >= limit:
                return round(window - (now - q[0]), 1) + 0.1
            q.append(now)
            return 0.0
