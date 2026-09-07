from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from web_server.app import create_app
from web_server.settings import WebSettings


def create_news_db(root: Path) -> None:
    target = root / "news" / f"{date.today().isoformat()}.db"
    target.parent.mkdir(parents=True)
    schema = Path(__file__).parents[1] / "trendradar" / "storage" / "schema.sql"
    with closing(sqlite3.connect(target)) as conn:
        conn.executescript(schema.read_text(encoding="utf-8"))
        conn.executemany(
            "INSERT INTO platforms(id,name) VALUES (?,?)",
            [("alpha", "Alpha"), ("beta", "Beta")],
        )
        for index, (title, platform) in enumerate(
            [("中国人工智能产业发展", "alpha"), ("人工智能模型发布", "beta")], start=1
        ):
            cur = conn.execute(
                """
                INSERT INTO news_items(title, platform_id, rank, url, first_crawl_time, last_crawl_time)
                VALUES (?, ?, ?, ?, '09:00', '10:00')
                """,
                (title, platform, index, f"https://example.com/{index}"),
            )
            conn.execute(
                "INSERT INTO rank_history(news_item_id,rank,crawl_time) VALUES (?,?,'09:00')",
                (cur.lastrowid, index),
            )
        crawl = conn.execute("INSERT INTO crawl_records(crawl_time,total_items) VALUES ('10:00',2)")
        conn.executemany(
            "INSERT INTO crawl_source_status(crawl_record_id,platform_id,status) VALUES (?,?,?)",
            [(crawl.lastrowid, "alpha", "success"), (crawl.lastrowid, "beta", "success")],
        )
        conn.commit()


def test_read_api_matrix(monkeypatch, tmp_path):
    output = tmp_path / "output"
    create_news_db(output)
    monkeypatch.setenv("TRENDRADAR_API_KEY", "test-key")
    settings = WebSettings(
        project_root=Path(__file__).parents[1],
        output_root_override=output,
        cache_ttl_overrides={"default": 0},
    )
    app = create_app(settings=settings)
    today = date.today().isoformat()
    calls = [
        ("/api/system/status", {}),
        ("/api/system/dates", {}),
        ("/api/system/schedule", {}),
        ("/api/system/health/sources", {}),
        ("/api/news/latest", {"limit": 1, "offset": 1, "include_url": True}),
        (f"/api/news/date/{today}", {"limit": 2}),
        ("/api/news/search", {"query": "人工智能", "range": "今天", "include_url": True}),
        ("/api/topics/trending", {"top_n": 5}),
        ("/api/analytics/topic-trend", {"topic": "人工智能", "range": "今天"}),
        ("/api/analytics/topic-trend", {"topic": "人工智能", "range": "今天", "analysis_type": "lifecycle"}),
        ("/api/analytics/insights", {"range": "今天"}),
        ("/api/analytics/viral", {}),
        ("/api/analytics/predict", {}),
        ("/api/analytics/compare-platforms", {"topic": "人工智能", "range": "今天"}),
        ("/api/analytics/aggregate", {"range": "今天"}),
        ("/api/topics/keyword-series", {"words": "人工智能", "date": today}),
        ("/api/rss/feeds-status", {}),
        ("/api/rss/latest", {}),
        ("/api/reports", {"offset": 0, "limit": 10}),
        ("/api/analytics/sentiment/prompt", {"topic": "人工智能", "range": "今天"}),
        ("/api/analytics/sentiment/results", {"limit": 5, "offset": 0}),
    ]
    with TestClient(app) as client:
        for path, params in calls:
            response = client.get(path, params=params)
            assert response.status_code in {200, 404, 429}, (path, response.text)
            assert response.headers["x-content-type-options"] == "nosniff"


def test_compare_ranges_and_parameter_errors(monkeypatch, tmp_path):
    output = tmp_path / "output"
    create_news_db(output)
    settings = WebSettings(project_root=Path(__file__).parents[1], output_root_override=output)
    app = create_app(settings=settings)
    today = date.today().isoformat()
    with TestClient(app) as client:
        response = client.get(
            "/api/analytics/compare-periods",
            params={
                "period_a_start": today,
                "period_a_end": today,
                "period_b_start": today,
                "period_b_end": today,
            },
        )
        assert response.status_code == 200
        assert client.get("/api/news/search", params={"query": "x", "search_mode": "bad"}).status_code == 400
        assert client.get("/api/analytics/compare-periods").status_code == 400
        assert client.get("/api/topics/keyword-series", params={"words": ""}).status_code == 400
