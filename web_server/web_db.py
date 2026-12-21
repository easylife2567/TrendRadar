"""TrendRadar Web-owned SQLite state.

Only the Web service and fixed systemd workers write this database. News/RSS
databases stay owned by the crawler and are always opened read-only by Web.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ai_sentiment_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    topic TEXT NOT NULL DEFAULT '',
    date_start TEXT NOT NULL,
    date_end TEXT NOT NULL,
    platforms TEXT NOT NULL DEFAULT '',
    prompt_hash TEXT NOT NULL,
    result_json TEXT NOT NULL,
    model TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(topic, date_start, date_end, platforms, prompt_hash)
);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN ('pipeline', 'crawl', 'sentiment')),
    status TEXT NOT NULL CHECK(status IN ('queued', 'running', 'succeeded', 'failed')),
    payload_json TEXT NOT NULL DEFAULT '{}',
    result_json TEXT,
    error_code TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_jobs_kind_status_created
ON jobs(kind, status, created_at);

CREATE TABLE IF NOT EXISTS migrations (
    name TEXT PRIMARY KEY,
    completed_at TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}'
);
"""

_SECRET_RE = re.compile(
    r"(?i)(api[_-]?key|authorization|bearer|password|secret|token)\s*[:=]\s*[^\s,;]+"
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def redact_error(value: object, limit: int = 400) -> str:
    text = str(value or "")
    text = _SECRET_RE.sub(r"\1=<redacted>", text)
    return text.replace("\n", " ")[:limit]


class WebDatabase:
    """Small transaction-oriented store for Web state and job coordination."""

    def __init__(self, output_root: str | Path):
        self.output_root = Path(output_root)
        self.directory = self.output_root / "web"
        self.path = self.directory / "web.db"
        self._init_lock = threading.Lock()
        self._initialized = False

    def initialize(self) -> None:
        if self._initialized:
            return
        with self._init_lock:
            if self._initialized:
                return
            self.directory.mkdir(parents=True, exist_ok=True)
            with self.connect() as conn:
                conn.executescript(_SCHEMA)
            self._initialized = True

    @contextmanager
    def connect(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.path), timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # ---- lifecycle and migrations ----

    def mark_interrupted_jobs(self) -> int:
        """Mark jobs that cannot survive a Web/service restart as retryable failures."""
        self.initialize()
        now = utc_now()
        with self.connect() as conn:
            cur = conn.execute(
                """
                UPDATE jobs
                   SET status='failed', error_code='SERVICE_RESTARTED',
                       error_message='服务重启中断了任务，可安全重试',
                       finished_at=?, updated_at=?
                 WHERE status IN ('queued', 'running')
                """,
                (now, now),
            )
            return cur.rowcount

    def migrate_legacy_sentiment(self) -> int:
        """Idempotently copy legacy sentiment rows from daily news databases."""
        self.initialize()
        migration = "sentiment-news-to-web-v1"
        with self.connect() as conn:
            if conn.execute("SELECT 1 FROM migrations WHERE name=?", (migration,)).fetchone():
                return 0

        copied = 0
        news_dir = self.output_root / "news"
        for source in sorted(news_dir.glob("*.db")) if news_dir.is_dir() else []:
            try:
                uri = f"file:{source.resolve()}?mode=ro"
                legacy = sqlite3.connect(uri, uri=True, timeout=5)
                try:
                    exists = legacy.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ai_sentiment_results'"
                    ).fetchone()
                    if not exists:
                        continue
                    rows = legacy.execute(
                        """
                        SELECT topic, date_start, date_end, platforms, prompt_hash,
                               result_json, model, created_at
                          FROM ai_sentiment_results
                        """
                    ).fetchall()
                finally:
                    legacy.close()
            except sqlite3.Error:
                continue

            with self.connect() as target:
                before = target.total_changes
                target.executemany(
                    """
                    INSERT OR IGNORE INTO ai_sentiment_results
                        (topic, date_start, date_end, platforms, prompt_hash,
                         result_json, model, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )
                copied += target.total_changes - before

        with self.connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO migrations(name, completed_at, details_json) VALUES (?, ?, ?)",
                (migration, utc_now(), json.dumps({"copied": copied})),
            )
        return copied

    # ---- generic jobs ----

    def create_job(self, kind: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        self.initialize()
        task_id = str(uuid.uuid4())
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO jobs(id, kind, status, payload_json, created_at, updated_at)
                VALUES (?, ?, 'queued', ?, ?, ?)
                """,
                (task_id, kind, json.dumps(payload or {}, ensure_ascii=False), now, now),
            )
        return self.get_job(task_id) or {"task_id": task_id, "kind": kind, "status": "queued"}

    def find_active(self, kind: str) -> dict[str, Any] | None:
        self.initialize()
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM jobs WHERE kind=? AND status IN ('queued','running')
                ORDER BY created_at LIMIT 1
                """,
                (kind,),
            ).fetchone()
        return self._job_dict(row) if row else None

    def claim_next(self, kind: str) -> dict[str, Any] | None:
        self.initialize()
        now = utc_now()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM jobs WHERE kind=? AND status='queued' ORDER BY created_at LIMIT 1",
                (kind,),
            ).fetchone()
            if not row:
                conn.commit()
                return None
            conn.execute(
                "UPDATE jobs SET status='running', started_at=?, updated_at=? WHERE id=? AND status='queued'",
                (now, now, row["id"]),
            )
            conn.commit()
        return self.get_job(row["id"])

    def start(self, task_id: str) -> bool:
        self.initialize()
        now = utc_now()
        with self.connect() as conn:
            cur = conn.execute(
                """
                UPDATE jobs SET status='running', started_at=?, updated_at=?
                 WHERE id=? AND status='queued'
                """,
                (now, now, task_id),
            )
            return cur.rowcount == 1

    def succeed(self, task_id: str, result: dict[str, Any] | None = None) -> None:
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE jobs SET status='succeeded', result_json=?, error_code=NULL,
                    error_message=NULL, finished_at=?, updated_at=? WHERE id=?
                """,
                (json.dumps(result or {}, ensure_ascii=False), now, now, task_id),
            )

    def fail(
        self,
        task_id: str,
        code: str,
        message: object,
        result: dict[str, Any] | None = None,
    ) -> None:
        now = utc_now()
        result_json = json.dumps(result, ensure_ascii=False) if result is not None else None
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE jobs SET status='failed', result_json=?, error_code=?, error_message=?,
                    finished_at=?, updated_at=? WHERE id=?
                """,
                (result_json, code, redact_error(message), now, now, task_id),
            )

    def get_job(self, task_id: str) -> dict[str, Any] | None:
        self.initialize()
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (task_id,)).fetchone()
        return self._job_dict(row) if row else None

    def latest_job(self, kind: str) -> dict[str, Any] | None:
        self.initialize()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE kind=? ORDER BY created_at DESC LIMIT 1", (kind,)
            ).fetchone()
        return self._job_dict(row) if row else None

    @staticmethod
    def _job_dict(row: sqlite3.Row) -> dict[str, Any]:
        def decoded(name: str) -> Any:
            raw = row[name]
            if raw is None:
                return None
            try:
                return json.loads(raw)
            except (TypeError, ValueError):
                return None

        return {
            "task_id": row["id"],
            "kind": row["kind"],
            "status": row["status"],
            "payload": decoded("payload_json") or {},
            "result": decoded("result_json"),
            "error": (
                {"code": row["error_code"], "message": row["error_message"]}
                if row["error_code"] else None
            ),
            "created_at": row["created_at"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
            "updated_at": row["updated_at"],
        }
