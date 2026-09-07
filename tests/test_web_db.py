from __future__ import annotations

import json
import sqlite3
from contextlib import closing

from web_server.sentiment_store import SentimentStore
from web_server.web_db import WebDatabase, redact_error


def test_job_state_machine_and_restart(tmp_path):
    db = WebDatabase(tmp_path)
    first = db.create_job("crawl", {"platforms": ["fixture"]})
    assert first["status"] == "queued"
    assert db.find_active("crawl")["task_id"] == first["task_id"]
    claimed = db.claim_next("crawl")
    assert claimed["status"] == "running"
    db.succeed(first["task_id"], {"count": 1})
    assert db.get_job(first["task_id"])["result"] == {"count": 1}

    second = db.create_job("pipeline")
    assert db.mark_interrupted_jobs() == 1
    failed = db.get_job(second["task_id"])
    assert failed["status"] == "failed"
    assert failed["error"]["code"] == "SERVICE_RESTARTED"


def test_job_failures_are_redacted(tmp_path):
    db = WebDatabase(tmp_path)
    job = db.create_job("pipeline")
    db.fail(job["task_id"], "FAILED", "token=supersecret path\ncontinued")
    message = db.get_job(job["task_id"])["error"]["message"]
    assert "supersecret" not in message
    assert "\n" not in message
    assert "<redacted>" in redact_error("api_key=abc")


def test_legacy_sentiment_migration_is_idempotent(tmp_path):
    news = tmp_path / "news"
    news.mkdir()
    with closing(sqlite3.connect(news / "2026-01-02.db")) as conn:
        conn.execute(
            """
            CREATE TABLE ai_sentiment_results(
              id INTEGER PRIMARY KEY, topic TEXT, date_start TEXT, date_end TEXT,
              platforms TEXT, prompt_hash TEXT, result_json TEXT, model TEXT, created_at TEXT,
              UNIQUE(topic,date_start,date_end,platforms,prompt_hash))
            """
        )
        conn.execute(
            "INSERT INTO ai_sentiment_results VALUES (1,'AI','2026-01-01','2026-01-02','', 'hash', ?, 'model','2026-01-02T00:00:00Z')",
            (json.dumps({"summary": "ok"}),),
        )
        conn.commit()
    db = WebDatabase(tmp_path)
    assert db.migrate_legacy_sentiment() == 1
    assert db.migrate_legacy_sentiment() == 0
    row = SentimentStore(tmp_path).find(
        date_end=__import__("datetime").date(2026, 1, 2),
        topic="AI",
        date_start="2026-01-01",
        date_end_str="2026-01-02",
        platforms="",
        prompt_hash="hash",
    )
    assert row["result"] == {"summary": "ok"}


def test_sentiment_store_pagination(tmp_path):
    store = SentimentStore(tmp_path)
    for number in range(3):
        store.save(
            date_end=__import__("datetime").date(2026, 1, 2),
            topic=f"topic-{number}",
            date_start="2026-01-01",
            date_end_str="2026-01-02",
            platforms="",
            prompt_hash=f"hash-{number}",
            result={"n": number},
            model="fixture",
        )
    rows = store.query(limit=1, offset=1)
    assert len(rows) == 1
