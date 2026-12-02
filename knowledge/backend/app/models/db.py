"""SQLite — канонический реестр всех данных приложения.

Здесь хранится ИСТИНА: документы, чанки (с полным текстом и метаданными),
история диалогов, трейсы запросов и отчёты eval-прогонов.

В Chroma (см. services/vector_store.py) лежат только вектора и id чанков —
если удалить Chroma, всё можно восстановить из этой базы.

Класс Database — тонкая обёртка над sqlite3 с методами-репозиториями.
Никакого ORM: SQL-запросы видны как есть, это учебный проект.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
  id TEXT PRIMARY KEY,
  filename TEXT NOT NULL,
  filetype TEXT NOT NULL,
  source_type TEXT NOT NULL,
  collection TEXT NOT NULL DEFAULT 'default',
  sha256 TEXT NOT NULL,
  size_bytes INTEGER NOT NULL,
  num_pages INTEGER,
  status TEXT NOT NULL,
  error TEXT,
  ocr_used INTEGER NOT NULL DEFAULT 0,
  force_ocr INTEGER NOT NULL DEFAULT 0,
  stored_path TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  indexed_at TEXT,
  index_fingerprint TEXT
);

CREATE TABLE IF NOT EXISTS chunks (
  id TEXT PRIMARY KEY,
  doc_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  chunk_index INTEGER NOT NULL,
  text TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  page INTEGER,
  heading_path TEXT,
  issue_key TEXT,
  path TEXT,
  language TEXT,
  metadata_json TEXT NOT NULL DEFAULT '{}',
  embedded INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_doc_id ON chunks(doc_id);

CREATE TABLE IF NOT EXISTS collections (
  name TEXT PRIMARY KEY,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS qa_history (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL,
  role TEXT NOT NULL,
  content TEXT NOT NULL,
  citations_json TEXT,
  trace_id TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_history_session ON qa_history(session_id);

CREATE TABLE IF NOT EXISTS query_traces (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  question TEXT,
  rewritten_query TEXT,
  params_json TEXT,
  stages_json TEXT,
  chunks_json TEXT,
  final_prompt TEXT,
  answer TEXT,
  usage_json TEXT,
  session_id TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS eval_runs (
  id TEXT PRIMARY KEY,
  dataset_name TEXT NOT NULL,
  created_at TEXT NOT NULL,
  settings_json TEXT NOT NULL,
  summary_json TEXT NOT NULL,
  results_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS app_state (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
"""


def utc_now() -> str:
    """Текущее время в ISO-формате (UTC) — единый формат дат в базе."""
    return datetime.now(UTC).isoformat()


class Database:
    """Обёртка над sqlite3 с методами-репозиториями.

    Одно соединение на приложение + блокировка на запись:
    для учебного однопользовательского приложения этого достаточно.
    """

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        try:
            self._conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.OperationalError:
            # WAL требует файловых блокировок, которых нет на bind-mount
            # томах Docker Desktop (Windows/macOS). Откатываемся на обычный
            # журнал — для однопользовательского приложения этого достаточно.
            self._conn.execute("PRAGMA journal_mode=DELETE")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    # ── низкоуровневые помощники ─────────────────────────────────────

    def _execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return cur

    def _query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    # ── documents ────────────────────────────────────────────────────

    def insert_document(self, doc: dict[str, Any]) -> None:
        now = utc_now()
        self._execute(
            """INSERT INTO documents
               (id, filename, filetype, source_type, collection, sha256, size_bytes,
                num_pages, status, error, ocr_used, force_ocr, stored_path,
                created_at, updated_at, indexed_at, index_fingerprint)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                doc["id"], doc["filename"], doc["filetype"], doc["source_type"],
                doc["collection"], doc["sha256"], doc["size_bytes"],
                doc.get("num_pages"), doc["status"], doc.get("error"),
                int(doc.get("ocr_used", False)), int(doc.get("force_ocr", False)),
                doc["stored_path"], now, now, doc.get("indexed_at"),
                doc.get("index_fingerprint"),
            ),
        )

    def update_document(self, doc_id: str, **fields: Any) -> None:
        """Обновить отдельные поля документа (status, error, num_pages, ...)."""
        if not fields:
            return
        fields["updated_at"] = utc_now()
        cols = ", ".join(f"{name} = ?" for name in fields)
        self._execute(
            f"UPDATE documents SET {cols} WHERE id = ?",  # noqa: S608 — имена полей из кода
            (*fields.values(), doc_id),
        )

    def get_document(self, doc_id: str) -> dict[str, Any] | None:
        rows = self._query("SELECT * FROM documents WHERE id = ?", (doc_id,))
        return dict(rows[0]) if rows else None

    def list_documents(self, collection: str | None = None) -> list[dict[str, Any]]:
        if collection:
            rows = self._query(
                "SELECT * FROM documents WHERE collection = ? ORDER BY created_at DESC",
                (collection,),
            )
        else:
            rows = self._query("SELECT * FROM documents ORDER BY created_at DESC")
        return [dict(r) for r in rows]

    def find_document_by_sha256(self, sha256: str, collection: str) -> dict[str, Any] | None:
        rows = self._query(
            "SELECT * FROM documents WHERE sha256 = ? AND collection = ?",
            (sha256, collection),
        )
        return dict(rows[0]) if rows else None

    def find_document_by_filename(self, filename: str, collection: str) -> dict[str, Any] | None:
        rows = self._query(
            "SELECT * FROM documents WHERE filename = ? AND collection = ?",
            (filename, collection),
        )
        return dict(rows[0]) if rows else None

    def delete_document(self, doc_id: str) -> None:
        """Удалить документ и его чанки (каскадом)."""
        self._execute("DELETE FROM documents WHERE id = ?", (doc_id,))

    def reset_stuck_documents(self) -> int:
        """Сбросить документы, зависшие в промежуточных статусах.

        Вызывается при старте приложения: если backend перезапустили
        посреди индексации, задача пропала вместе с процессом, и документы
        остались бы «индексируются» навсегда.
        """
        cur = self._execute(
            """UPDATE documents
               SET status = 'uploaded',
                   error = 'Индексация была прервана перезапуском — запустите её заново.'
               WHERE status IN ('parsing', 'ocr', 'chunking', 'indexing')"""
        )
        return cur.rowcount

    # ── chunks ───────────────────────────────────────────────────────

    def replace_chunks(self, doc_id: str, chunks: list[dict[str, Any]]) -> None:
        """Заменить все чанки документа новым набором (в одной транзакции)."""
        now = utc_now()
        with self._lock:
            self._conn.execute("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))
            self._conn.executemany(
                """INSERT INTO chunks
                   (id, doc_id, chunk_index, text, sha256, page, heading_path,
                    issue_key, path, language, metadata_json, embedded, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                [
                    (
                        c["id"], doc_id, c["chunk_index"], c["text"], c["sha256"],
                        c.get("page"), c.get("heading_path"), c.get("issue_key"),
                        c.get("path"), c.get("language"),
                        json.dumps(c.get("metadata", {}), ensure_ascii=False),
                        int(c.get("embedded", False)), now,
                    )
                    for c in chunks
                ],
            )
            self._conn.commit()

    def get_chunks(self, doc_id: str) -> list[dict[str, Any]]:
        rows = self._query(
            "SELECT * FROM chunks WHERE doc_id = ? ORDER BY chunk_index", (doc_id,)
        )
        return [dict(r) for r in rows]

    def get_chunks_by_ids(self, chunk_ids: list[str]) -> list[dict[str, Any]]:
        if not chunk_ids:
            return []
        placeholders = ",".join("?" * len(chunk_ids))
        rows = self._query(
            f"SELECT * FROM chunks WHERE id IN ({placeholders})",  # noqa: S608
            tuple(chunk_ids),
        )
        # Вернуть в том же порядке, в каком просили
        by_id = {r["id"]: dict(r) for r in rows}
        return [by_id[cid] for cid in chunk_ids if cid in by_id]

    def all_chunks(
        self,
        collection: str | None = None,
        source_type: str | None = None,
        doc_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Все чанки с фильтрами — из них строится BM25-индекс."""
        sql = (
            "SELECT chunks.*, documents.filename, documents.collection AS collection, "
            "documents.source_type AS doc_source_type "
            "FROM chunks JOIN documents ON documents.id = chunks.doc_id"
        )
        conditions, params = [], []
        if collection:
            conditions.append("documents.collection = ?")
            params.append(collection)
        if source_type:
            conditions.append("documents.source_type = ?")
            params.append(source_type)
        if doc_id:
            conditions.append("chunks.doc_id = ?")
            params.append(doc_id)
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        sql += " ORDER BY chunks.doc_id, chunks.chunk_index"
        return [dict(r) for r in self._query(sql, tuple(params))]

    def mark_chunks_embedded(self, chunk_ids: list[str]) -> None:
        if not chunk_ids:
            return
        placeholders = ",".join("?" * len(chunk_ids))
        self._execute(
            f"UPDATE chunks SET embedded = 1 WHERE id IN ({placeholders})",  # noqa: S608
            tuple(chunk_ids),
        )

    def chunk_counts_by_doc(self) -> dict[str, int]:
        rows = self._query("SELECT doc_id, COUNT(*) AS n FROM chunks GROUP BY doc_id")
        return {r["doc_id"]: r["n"] for r in rows}

    # ── collections ──────────────────────────────────────────────────

    def ensure_collection(self, name: str) -> None:
        self._execute(
            "INSERT OR IGNORE INTO collections (name, created_at) VALUES (?, ?)",
            (name, utc_now()),
        )

    def list_collections(self) -> list[dict[str, Any]]:
        rows = self._query(
            """SELECT collections.name,
                      COUNT(DISTINCT documents.id) AS documents,
                      COUNT(chunks.id) AS chunks
               FROM collections
               LEFT JOIN documents ON documents.collection = collections.name
               LEFT JOIN chunks ON chunks.doc_id = documents.id
               GROUP BY collections.name
               ORDER BY collections.name"""
        )
        return [dict(r) for r in rows]

    def delete_collection(self, name: str) -> None:
        self._execute("DELETE FROM collections WHERE name = ?", (name,))

    # ── qa_history ───────────────────────────────────────────────────

    def add_history_message(self, msg: dict[str, Any]) -> None:
        self._execute(
            """INSERT INTO qa_history (id, session_id, role, content, citations_json,
                                       trace_id, created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (
                msg["id"], msg["session_id"], msg["role"], msg["content"],
                json.dumps(msg.get("citations", []), ensure_ascii=False),
                msg.get("trace_id"), utc_now(),
            ),
        )

    def get_history(self, session_id: str, limit: int = 100) -> list[dict[str, Any]]:
        rows = self._query(
            """SELECT * FROM (
                 SELECT * FROM qa_history WHERE session_id = ?
                 ORDER BY created_at DESC LIMIT ?
               ) ORDER BY created_at ASC""",
            (session_id, limit),
        )
        return [dict(r) for r in rows]

    def list_sessions(self) -> list[str]:
        rows = self._query(
            "SELECT DISTINCT session_id FROM qa_history ORDER BY session_id"
        )
        return [r["session_id"] for r in rows]

    def delete_history(self, session_id: str | None = None) -> None:
        if session_id:
            self._execute("DELETE FROM qa_history WHERE session_id = ?", (session_id,))
        else:
            self._execute("DELETE FROM qa_history")

    # ── query_traces ─────────────────────────────────────────────────

    def save_trace(self, trace: dict[str, Any]) -> None:
        self._execute(
            """INSERT INTO query_traces
               (id, kind, question, rewritten_query, params_json, stages_json,
                chunks_json, final_prompt, answer, usage_json, session_id, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                trace["id"], trace["kind"], trace.get("question"),
                trace.get("rewritten_query"),
                json.dumps(trace.get("params", {}), ensure_ascii=False),
                json.dumps(trace.get("stages", []), ensure_ascii=False),
                json.dumps(trace.get("chunks", []), ensure_ascii=False),
                trace.get("final_prompt"), trace.get("answer"),
                json.dumps(trace.get("usage", {}), ensure_ascii=False),
                trace.get("session_id"), utc_now(),
            ),
        )

    def get_trace(self, trace_id: str) -> dict[str, Any] | None:
        rows = self._query("SELECT * FROM query_traces WHERE id = ?", (trace_id,))
        return dict(rows[0]) if rows else None

    def prune_traces(self, keep_last: int) -> None:
        """Оставить только keep_last последних трейсов (ретеншн приватных данных)."""
        self._execute(
            """DELETE FROM query_traces WHERE id NOT IN (
                 SELECT id FROM query_traces ORDER BY created_at DESC LIMIT ?
               )""",
            (keep_last,),
        )

    def delete_all_traces(self) -> None:
        self._execute("DELETE FROM query_traces")

    def recent_traces(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self._query(
            "SELECT * FROM query_traces ORDER BY created_at DESC LIMIT ?", (limit,)
        )
        return [dict(r) for r in rows]

    def trace_stats(self) -> dict[str, Any]:
        """Агрегаты по трейсам для страницы статистики."""
        rows = self._query(
            "SELECT kind, stages_json FROM query_traces"
        )
        totals: dict[str, list[float]] = {"ask": [], "search": []}
        counts = {"ask": 0, "search": 0}
        for r in rows:
            kind = "ask" if r["kind"] in ("ask", "compare") else "search"
            counts[kind] += 1
            stages = json.loads(r["stages_json"] or "[]")
            total_ms = sum(s.get("duration_ms", 0) for s in stages)
            if total_ms:
                totals[kind].append(total_ms)
        return {
            "questions_asked": counts["ask"],
            "searches": counts["search"],
            "avg_answer_ms": (sum(totals["ask"]) / len(totals["ask"])) if totals["ask"] else None,
            "avg_search_ms": (
                sum(totals["search"]) / len(totals["search"]) if totals["search"] else None
            ),
        }

    # ── eval_runs ────────────────────────────────────────────────────

    def save_eval_run(self, run: dict[str, Any]) -> None:
        self._execute(
            """INSERT INTO eval_runs (id, dataset_name, created_at, settings_json,
                                      summary_json, results_json)
               VALUES (?,?,?,?,?,?)""",
            (
                run["id"], run["dataset_name"], run.get("created_at") or utc_now(),
                json.dumps(run.get("settings", {}), ensure_ascii=False),
                json.dumps(run.get("summary", {}), ensure_ascii=False),
                json.dumps(run.get("rows", []), ensure_ascii=False),
            ),
        )

    def get_eval_run(self, run_id: str) -> dict[str, Any] | None:
        rows = self._query("SELECT * FROM eval_runs WHERE id = ?", (run_id,))
        return dict(rows[0]) if rows else None

    def list_eval_runs(self) -> list[dict[str, Any]]:
        rows = self._query("SELECT * FROM eval_runs ORDER BY created_at DESC")
        return [dict(r) for r in rows]

    # ── app_state ────────────────────────────────────────────────────

    def state_get(self, key: str) -> str | None:
        rows = self._query("SELECT value FROM app_state WHERE key = ?", (key,))
        return rows[0]["value"] if rows else None

    def state_set(self, key: str, value: str) -> None:
        self._execute(
            "INSERT INTO app_state (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    # ── статистика ───────────────────────────────────────────────────

    def counts(self) -> dict[str, int]:
        docs = self._query("SELECT COUNT(*) AS n FROM documents")[0]["n"]
        chunks = self._query("SELECT COUNT(*) AS n FROM chunks")[0]["n"]
        pages = self._query("SELECT COALESCE(SUM(num_pages), 0) AS n FROM documents")[0]["n"]
        collections = self._query("SELECT COUNT(*) AS n FROM collections")[0]["n"]
        return {"documents": docs, "chunks": chunks, "pages": pages, "collections": collections}

    def wipe_all(self) -> None:
        """Опасная зона: удалить все данные из всех таблиц."""
        with self._lock:
            for table in (
                "chunks", "documents", "collections", "qa_history",
                "query_traces", "eval_runs", "app_state",
            ):
                self._conn.execute(f"DELETE FROM {table}")  # noqa: S608 — имена таблиц из кода
            self._conn.commit()
