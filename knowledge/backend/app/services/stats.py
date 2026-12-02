"""StatsService — агрегированная статистика для страницы «Статистика»."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from backend.app.core.settings import AppPaths
from backend.app.models.db import Database
from backend.app.services.trace import TraceService


def directory_size(path: Path) -> int:
    """Размер каталога в байтах (рекурсивно)."""
    if not path.exists():
        return 0
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


class StatsService:
    def __init__(self, db: Database, paths: AppPaths, traces: TraceService):
        self.db = db
        self.paths = paths
        self.traces = traces

    def collect(self) -> dict[str, Any]:
        counts = self.db.counts()
        trace_stats = self.db.trace_stats()
        db_file = self.paths.storage_dir / "app.db"
        db_size = (db_file.stat().st_size if db_file.exists() else 0) + directory_size(
            self.paths.storage_dir / "chroma"
        )
        return {
            "documents": counts["documents"],
            "pages": counts["pages"],
            "chunks": counts["chunks"],
            "collections": counts["collections"],
            "db_size_bytes": db_size,
            "questions_asked": trace_stats["questions_asked"],
            "searches": trace_stats["searches"],
            "avg_search_ms": trace_stats["avg_search_ms"],
            "avg_answer_ms": trace_stats["avg_answer_ms"],
            "recent_traces": self.traces.recent(limit=15),
        }
