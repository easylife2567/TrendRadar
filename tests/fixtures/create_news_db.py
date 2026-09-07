#!/usr/bin/env python3
"""Generate the tiny deterministic SQLite fixture used by API smoke tests."""

from __future__ import annotations

import argparse
import sqlite3
from contextlib import closing
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("--schema", type=Path, default=Path("trendradar/storage/schema.sql"))
    args = parser.parse_args()
    args.path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(args.path)) as conn:
        conn.executescript(args.schema.read_text(encoding="utf-8"))
        conn.execute("INSERT INTO platforms(id, name) VALUES ('fixture', 'Fixture News')")
        conn.execute(
            """
            INSERT INTO news_items(title, platform_id, rank, url, first_crawl_time, last_crawl_time)
            VALUES ('中国人工智能发展测试新闻', 'fixture', 1, 'https://example.com/news', '09:00', '09:00')
            """
        )
        item_id = conn.execute("SELECT id FROM news_items LIMIT 1").fetchone()[0]
        conn.execute("INSERT INTO rank_history(news_item_id, rank, crawl_time) VALUES (?, 1, '09:00')", (item_id,))
        cur = conn.execute("INSERT INTO crawl_records(crawl_time, total_items) VALUES ('09:00', 1)")
        conn.execute(
            "INSERT INTO crawl_source_status(crawl_record_id, platform_id, status) VALUES (?, 'fixture', 'success')",
            (cur.lastrowid,),
        )
        conn.commit()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
