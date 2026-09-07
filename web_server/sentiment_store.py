"""Sentiment results stored only in ``output/web/web.db``."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import date
from pathlib import Path

from .web_db import WebDatabase, utc_now


class SentimentStore:
    """Read/write facade with an idempotent legacy news-db migration."""

    _migration_lock = threading.Lock()
    _migrated: set[str] = set()

    def __init__(self, output_root: Path):
        self.db = WebDatabase(output_root)
        key = str(self.db.path.resolve())
        if key not in self._migrated:
            with self._migration_lock:
                if key not in self._migrated:
                    self.db.migrate_legacy_sentiment()
                    self._migrated.add(key)

    def save(
        self,
        *,
        date_end: date,
        topic: str,
        date_start: str,
        date_end_str: str,
        platforms: str,
        prompt_hash: str,
        result: dict,
        model: str,
    ) -> None:
        del date_end  # retained for API compatibility with the old per-day store
        sql = """
        INSERT OR IGNORE INTO ai_sentiment_results
            (topic, date_start, date_end, platforms, prompt_hash, result_json, model, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """
        with self.db.connect() as conn:
            conn.execute(
                sql,
                (
                    topic,
                    date_start,
                    date_end_str,
                    platforms,
                    prompt_hash,
                    json.dumps(result, ensure_ascii=False),
                    model,
                    utc_now(),
                ),
            )

    def find(
        self,
        *,
        date_end: date,
        topic: str,
        date_start: str,
        date_end_str: str,
        platforms: str,
        prompt_hash: str,
    ) -> dict | None:
        del date_end
        self.db.initialize()
        with self.db.connect() as conn:
            row = conn.execute(
                """
                SELECT result_json, model, created_at FROM ai_sentiment_results
                WHERE topic=? AND date_start=? AND date_end=? AND platforms=? AND prompt_hash=?
                LIMIT 1
                """,
                (topic, date_start, date_end_str, platforms, prompt_hash),
            ).fetchone()
        if not row:
            return None
        try:
            return {"result": json.loads(row[0]), "model": row[1], "created_at": row[2]}
        except (ValueError, TypeError):
            return None

    def query(
        self,
        *,
        topic: str | None = None,
        date_start: str | None = None,
        date_end: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict]:
        self.db.initialize()
        where = ["1=1"]
        params: list[object] = []
        if topic:
            where.append("topic = ?")
            params.append(topic)
        if date_start:
            where.append("date_end >= ?")
            params.append(date_start)
        if date_end:
            where.append("date_end <= ?")
            params.append(date_end)
        params.extend((int(limit), int(offset)))
        sql = f"""
        SELECT topic, date_start, date_end, platforms, prompt_hash, result_json, model, created_at
          FROM ai_sentiment_results
         WHERE {' AND '.join(where)}
         ORDER BY created_at DESC
         LIMIT ? OFFSET ?
        """
        with self.db.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        result_rows: list[dict] = []
        for row in rows:
            try:
                parsed = json.loads(row[5])
            except (ValueError, TypeError):
                continue
            result_rows.append(
                {
                    "topic": row[0],
                    "date_start": row[1],
                    "date_end": row[2],
                    "platforms": row[3],
                    "prompt_hash": row[4],
                    "result": parsed,
                    "model": row[6],
                    "created_at": row[7],
                }
            )
        return result_rows
