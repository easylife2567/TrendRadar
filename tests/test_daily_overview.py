from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from trendradar.__main__ import NewsAnalyzer
from trendradar.ai.analyzer import AIAnalysisResult
from trendradar.ai.persistence import load_ai_analysis_snapshot, save_ai_analysis_result
from web_server.app import create_app
from web_server.ratelimit import RateLimitMiddleware, _client_ip
from web_server.settings import WebSettings, load_web_settings

REPO_ROOT = Path(__file__).resolve().parent.parent


def _init_rich_day(output_root: Path, date_str: str = "2026-12-24", *, with_ai_filter: bool = True, with_rss: bool = True):
    """构造包含热榜、跨平台同题、排名脱榜断点、标题变更、AI筛选和 RSS 健康异常的隔离日库"""
    news_dir = output_root / "news"
    news_dir.mkdir(parents=True, exist_ok=True)
    news_db = news_dir / f"{date_str}.db"

    conn = sqlite3.connect(news_db)
    conn.executescript((REPO_ROOT / "trendradar" / "storage" / "schema.sql").read_text(encoding="utf-8"))
    if with_ai_filter:
        conn.executescript((REPO_ROOT / "trendradar" / "storage" / "ai_filter_schema.sql").read_text(encoding="utf-8"))

    conn.executemany(
        "INSERT INTO platforms(id, name) VALUES (?, ?)",
        [("weibo", "微博"), ("zhihu", "知乎"), ("baidu", "百度热搜")],
    )
    conn.executemany(
        "INSERT INTO crawl_records(id, crawl_time, total_items) VALUES (?, ?, ?)",
        [(1, "08-00", 3), (2, "10-00", 3), (3, "14-00", 3)],
    )
    conn.executemany(
        "INSERT INTO crawl_source_status(crawl_record_id, platform_id, status) VALUES (?, ?, ?)",
        [
            (1, "weibo", "success"),
            (1, "zhihu", "success"),
            (1, "baidu", "failed"),
            (2, "weibo", "success"),
            (2, "zhihu", "success"),
            (2, "baidu", "failed"),
            (3, "weibo", "success"),
            (3, "zhihu", "success"),
            (3, "baidu", "failed"),
        ],
    )
    # 两条跨平台同题 + 一条快速飙升
    conn.executemany(
        """
        INSERT INTO news_items(id, title, platform_id, rank, url, first_crawl_time, last_crawl_time, crawl_count)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (1, "人工智能大模型开源生态迎来新突破", "weibo", 1, "https://example.com/1", "08-00", "14-00", 3),
            (2, "人工智能大模型开源生态迎来重大突破", "zhihu", 2, "https://example.com/2", "08-00", "14-00", 2),
            (3, "新能源电池固态路线量产提速", "weibo", 3, "https://example.com/3", "10-00", "14-00", 2),
        ],
    )
    # id=1 08-00:#5 -> 10-00:脱榜(None) -> 14-00:#1
    conn.executemany(
        "INSERT INTO rank_history(news_item_id, rank, crawl_time) VALUES (?, ?, ?)",
        [
            (1, 5, "08-00"),
            (1, 1, "14-00"),
            (2, 4, "08-00"),
            (2, 2, "10-00"),
            (3, 18, "10-00"),
            (3, 3, "14-00"),
        ],
    )
    conn.execute(
        """
        INSERT INTO title_changes(news_item_id, old_title, new_title, changed_at)
        VALUES (1, '人工智能开源模型发布', '人工智能大模型开源生态迎来新突破', '2026-12-24 10:15:00')
        """
    )

    if with_ai_filter:
        conn.execute(
            """
            INSERT INTO ai_filter_tags(id, tag, description, priority, status, version, prompt_hash, created_at)
            VALUES (1, 'AI/大模型', '大模型与算力', 1, 'active', 1, 'ai_interests.txt:abc', '2026-12-24T08:00:00')
            """
        )
        conn.executemany(
            """
            INSERT INTO ai_filter_results(news_item_id, source_type, tag_id, relevance_score, status, created_at)
            VALUES (?, ?, 1, ?, 'active', '2026-12-24T08:05:00')
            """,
            [
                (1, "hotlist", 0.96),
                (10, "rss", 0.88),
            ],
        )
    conn.commit()
    conn.close()

    if with_rss:
        rss_dir = output_root / "rss"
        rss_dir.mkdir(parents=True, exist_ok=True)
        rss_db = rss_dir / f"{date_str}.db"
        rconn = sqlite3.connect(rss_db)
        rconn.executescript((REPO_ROOT / "trendradar" / "storage" / "rss_schema.sql").read_text(encoding="utf-8"))
        rconn.executemany(
            "INSERT INTO rss_feeds(id, name, feed_url) VALUES (?, ?, ?)",
            [("hn", "Hacker News", "https://hnrss.org/frontpage"), ("yahoo-fin", "雅虎财经", "https://finance.yahoo.com/rss")],
        )
        rconn.executemany(
            "INSERT INTO rss_crawl_records(id, crawl_time, total_items) VALUES (?, ?, ?)",
            [(1, "08-00", 1), (2, "10-00", 1), (3, "14-00", 1)],
        )
        rconn.executemany(
            "INSERT INTO rss_crawl_status(crawl_record_id, feed_id, status, error_message) VALUES (?, ?, ?, ?)",
            [
                (1, "hn", "success", None),
                (2, "hn", "success", None),
                (3, "hn", "success", None),
                (1, "yahoo-fin", "failed", "HTTP 429 Too Many Requests"),
                (2, "yahoo-fin", "failed", "HTTP 429 Too Many Requests"),
                (3, "yahoo-fin", "failed", "HTTP 429 Too Many Requests"),
            ],
        )
        rconn.execute(
            """
            INSERT INTO rss_items(id, title, feed_id, url, published_at, first_crawl_time, last_crawl_time)
            VALUES (10, 'Open Weights LLM Benchmark Report', 'hn', 'https://news.ycombinator.com/item?id=10', '2026-12-24T08:00:00Z', '08-00', '14-00')
            """
        )
        rconn.commit()
        rconn.close()


def _make_app(monkeypatch, tmp_path: Path, **setting_kwargs):
    monkeypatch.setenv("TRENDRADAR_API_KEY", "secret-admin-key")
    settings = WebSettings(
        project_root=REPO_ROOT,
        output_root_override=tmp_path / "output",
        env="prod",
        **setting_kwargs,
    )
    app = create_app(settings=settings)
    app.state.pipeline_runner.launch = lambda kind: SimpleNamespace(describe=lambda: f"unit={kind}")
    return app


def test_daily_overview_aggregation_and_ai_filter(monkeypatch, tmp_path):
    output_root = tmp_path / "output"
    _init_rich_day(output_root, "2026-12-24", with_ai_filter=True, with_rss=True)

    # 写入结构化 AI 深度分析快照（两窗口）
    save_ai_analysis_result(
        output_root,
        "2026-12-24",
        AIAnalysisResult(
            core_trends="午后核心趋势摘要",
            sentiment_controversy="舆论争议焦点",
            signals="弱信号观察",
            rss_insights="RSS 洞察",
            outlook_strategy="策略建议",
            standalone_summaries={"hackernews": "HN 讨论集中在开源大模型"},
            success=True,
            ai_mode="daily",
            total_news=50,
            analyzed_news=30,
        ),
        model="deepseek/deepseek-chat",
        period_key="afternoon_peek",
        period_name="午后速览",
        generated_at="2026-12-24T15:00:00+08:00",
    )
    save_ai_analysis_result(
        output_root,
        "2026-12-24",
        AIAnalysisResult(
            core_trends="晚间汇总核心趋势",
            success=True,
            ai_mode="daily",
            total_news=80,
            analyzed_news=50,
        ),
        model="deepseek/deepseek-chat",
        period_key="late_night",
        period_name="晚间汇总",
        generated_at="2026-12-24T22:00:00+08:00",
    )

    app = _make_app(monkeypatch, tmp_path)
    with TestClient(app) as client:
        resp = client.get("/api/daily/latest/overview")
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        data = body["data"]

        assert data["date"] == "2026-12-24"
        assert data["summary"]["platform_count"] == 2
        assert data["summary"]["rss_feed_count"] == 1
        assert data["summary"]["ai_filtered_count"] == 2
        assert data["summary"]["crawl_rounds"] == 3

        # 跨平台同题事件聚合 + 脱榜断点 None
        events = data["events"]
        assert len(events) >= 2
        multi = [e for e in events if e["is_multi_platform"]]
        assert len(multi) == 1
        assert multi[0]["platform_count"] == 2
        assert multi[0]["ai_tags"][0]["tag"] == "AI/大模型"
        assert multi[0]["title_change_count"] == 1
        assert multi[0]["sparkline"] == [5, None, 1]

        # 24h Top tracks 保留断点 None
        tracks = data["timeline"]["top_tracks"]
        assert data["timeline"]["crawl_times"] == ["08-00", "10-00", "14-00"]
        first_track = next(t for t in tracks if t["news_id"] == 1)
        assert first_track["ranks"] == [5, None, 1]
        assert data["timeline"]["heatmap"]["max_count"] >= 1

        # 采集健康：雅虎财经 429 与百度失败折叠在 degraded_sources
        degraded = data["source_health"]["degraded_sources"]
        yahoo = next(s for s in degraded if s["id"] == "yahoo-fin")
        assert yahoo["failed"] == 3
        assert "429" in yahoo["last_error"]

        # AI 筛选双向关联热榜 + RSS
        ai_filter = data["ai_filter"]
        assert ai_filter["available"] is True
        assert ai_filter["tags"][0]["hotlist_count"] == 1
        assert ai_filter["tags"][0]["rss_count"] == 1

        # 异动：标题变更 + 飙升榜（id=3 跃升 15 位）
        assert len(data["anomalies"]["title_changes"]) == 1
        risers = data["anomalies"]["rising_fast"]
        assert any(r["news_id"] == 3 and r["rank_jump"] == 15 for r in risers)

        # AI 深度分析两窗口保留且 latest_period 指向 late_night
        assert data["ai_analysis"]["latest_period"] == "late_night"
        assert set(data["ai_analysis"]["periods"].keys()) == {"afternoon_peek", "late_night"}
        assert data["ai_analysis"]["latest"]["core_trends"] == "晚间汇总核心趋势"


def test_daily_overview_legacy_report_fallback_and_old_db(monkeypatch, tmp_path):
    """旧日期无 ai_filter 表、无 RSS 库、无 AI JSON，但有旧静态 HTML 报告时优雅降级"""
    output_root = tmp_path / "output"
    _init_rich_day(output_root, "2026-12-20", with_ai_filter=False, with_rss=False)
    html_dir = output_root / "html" / "2026-12-20"
    html_dir.mkdir(parents=True)
    (html_dir / "22-05.html").write_text("<html><body>legacy daily report</body></html>", encoding="utf-8")

    app = _make_app(monkeypatch, tmp_path)
    with TestClient(app) as client:
        resp = client.get("/api/daily/2026-12-20/overview")
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["ai_analysis"] is None
        assert data["ai_filter"]["available"] is False
        assert data["legacy_report"]["available"] is True
        assert data["legacy_report"]["url"] == "/api/reports/2026-12-20/html"
        assert data["legacy_report"]["filename"] == "22-05.html"

        # 缺库日期返回 404 DATE_NOT_FOUND
        missing = client.get("/api/daily/2026-12-19/overview")
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "DATE_NOT_FOUND"

        # 非法日期返回 400 BAD_REQUEST
        bad = client.get("/api/daily/not-a-date/overview")
        assert bad.status_code == 400
        assert bad.json()["error"]["code"] == "BAD_REQUEST"


def test_ai_analysis_persistence_atomic_and_non_blocking(monkeypatch, tmp_path):
    """AI 深度分析落盘原子写入，且写入异常只记录 warning 不阻断主流程"""
    out = tmp_path / "output"
    saved = save_ai_analysis_result(
        out,
        "2026-12-24",
        AIAnalysisResult(core_trends="核心态势", success=True, ai_mode="daily"),
        model="gpt-4o-mini",
        period_key="afternoon_peek",
        generated_at="2026-12-24T15:01:00+08:00",
    )
    assert saved.is_file()
    snap = load_ai_analysis_snapshot(out, "2026-12-24")
    assert snap is not None
    assert snap["latest"]["core_trends"] == "核心态势"
    # 确保没有残留 .tmp 文件
    assert list(saved.parent.glob("*.tmp")) == []

    # 模拟落盘失败（例如目标目录为只读文件占位）时 _persist_ai_analysis_result 不抛异常
    blocker_file = tmp_path / "not-a-dir"
    blocker_file.write_text("file", encoding="utf-8")
    monkeypatch.setenv("TRENDRADAR_OUTPUT_ROOT", str(blocker_file))

    analyzer = NewsAnalyzer.__new__(NewsAnalyzer)
    analyzer.ctx = SimpleNamespace(
        config={"STORAGE": {"LOCAL": {"DATA_DIR": str(blocker_file)}}},
        format_date=lambda: "2026-12-24",
        get_time=lambda: __import__("datetime").datetime(2026, 12, 24, 15, 0, 0),
    )
    # 必须吞掉异常仅打印 warning，不中断调用方
    analyzer._persist_ai_analysis_result(
        result=AIAnalysisResult(core_trends="x", success=True),
        model="test-model",
        report_type="当日汇总",
        schedule=SimpleNamespace(period_key="afternoon_peek", period_name="午后速览"),
    )


def test_public_daily_isolation_and_strict_read_key(monkeypatch, tmp_path):
    """public_daily 公开只读白名单隔离 + 写/运维/检索端点 401 + require_read_key 最高优先级"""
    output_root = tmp_path / "output"
    _init_rich_day(output_root, "2026-12-24", with_ai_filter=True, with_rss=True)
    html_dir = output_root / "html" / "2026-12-24"
    html_dir.mkdir(parents=True)
    (html_dir / "15-00.html").write_text("<h1>report</h1>", encoding="utf-8")

    app = _make_app(monkeypatch, tmp_path, public_access_mode="public_daily")
    with TestClient(app) as client:
        # 匿名白名单端点必须全部放行
        overview = client.get("/api/daily/latest/overview")
        assert overview.status_code == 200
        assert overview.json()["data"]["access"]["readonly_public"] is True
        assert client.get("/api/daily/2026-12-24/overview").status_code == 200
        assert client.get("/api/system/dates").status_code == 200
        assert client.get("/api/news/item/2026-12-24/1/rank-history").status_code == 200
        assert client.get("/api/reports/2026-12-24/html").status_code == 200
        assert client.get("/api/reports/2026-12-24/download").status_code == 200

        # 非白名单读端点与运维/写端点匿名一律 401
        for protected_get in (
            "/api/system/status",
            "/api/system/schedule",
            "/api/system/health/sources",
            "/api/system/jobs/nonexistent",
            "/api/news/latest",
            "/api/news/date/2026-12-24",
            "/api/news/search?query=AI",
            "/api/topics/trending",
            "/api/analytics/viral",
            "/api/rss/feeds-status",
            "/api/reports",
            "/api/analytics/sentiment/results",
        ):
            r = client.get(protected_get)
            assert r.status_code == 401, f"{protected_get} expected 401, got {r.status_code}"
            assert r.json()["error"]["code"] == "UNAUTHORIZED"

        for protected_post in (
            "/api/crawl/trigger",
            "/api/pipeline/run",
            "/api/analytics/sentiment/run",
        ):
            r = client.post(protected_post, json={})
            assert r.status_code == 401, f"POST {protected_post} expected 401, got {r.status_code}"

        # 带正确 X-API-Key 后管理员可正常访问受保护端点
        ok_status = client.get("/api/system/status", headers={"X-API-Key": "secret-admin-key"})
        assert ok_status.status_code == 200

    # require_read_key=True（全站私密模式）优先级高于 public_daily
    strict_app = _make_app(
        monkeypatch, tmp_path, public_access_mode="public_daily", require_read_key=True
    )
    with TestClient(strict_app) as strict_client:
        assert strict_client.get("/api/daily/latest/overview").status_code == 401
        assert (
            strict_client.get("/api/daily/latest/overview", headers={"X-API-Key": "secret-admin-key"}).status_code
            == 200
        )


def test_trust_proxy_client_ip_and_spoofing_protection():
    """仅当 trust_proxy=True 且直连 peer 为本机回环时信任 CF-Connecting-IP > X-Real-IP > X-Forwarded-For"""
    loopback_scope = {
        "client": ("127.0.0.1", 54321),
        "headers": [
            (b"cf-connecting-ip", b"198.51.100.7"),
            (b"x-real-ip", b"198.51.100.8"),
            (b"x-forwarded-for", b"203.0.113.9, 10.0.0.1"),
        ],
    }
    assert _client_ip(loopback_scope, trust_proxy=True) == "198.51.100.7"
    assert _client_ip(loopback_scope, trust_proxy=False) == "127.0.0.1"

    # Caddy 场景：剥离 CF-Connecting-IP，由 Caddy 覆写 X-Real-IP 与 X-Forwarded-For 为真实客户端 IP
    caddy_scope = {
        "client": ("127.0.0.1", 54321),
        "headers": [
            (b"x-real-ip", b"198.51.100.42"),
            (b"x-forwarded-for", b"198.51.100.42"),
        ],
    }
    assert _client_ip(caddy_scope, trust_proxy=True) == "198.51.100.42"

    # 仅带 X-Real-IP 时亦兼容识别
    real_ip_only_scope = {
        "client": ("::1", 54321),
        "headers": [(b"x-real-ip", b"198.51.100.99")],
    }
    assert _client_ip(real_ip_only_scope, trust_proxy=True) == "198.51.100.99"

    ipv6_xff_scope = {
        "client": ("::1", 54321),
        "headers": [(b"x-forwarded-for", b"203.0.113.9, 10.0.0.1")],
    }
    assert _client_ip(ipv6_xff_scope, trust_proxy=True) == "203.0.113.9"

    # 非回环直连：即使 trust_proxy=True 也绝不信任伪造头（包括 X-Real-IP）
    external_scope = {
        "client": ("203.0.113.88", 54321),
        "headers": [
            (b"cf-connecting-ip", b"1.1.1.1"),
            (b"x-real-ip", b"3.3.3.3"),
            (b"x-forwarded-for", b"2.2.2.2"),
        ],
    }
    assert _client_ip(external_scope, trust_proxy=True) == "203.0.113.88"


def test_rate_limit_buckets_separated_by_forwarded_ip_only_when_trusted():
    """验证令牌桶在回环+trust_proxy下按真实访客 IP 隔离（兼容 Cloudflare 与 Caddy），伪造头对非回环来源无效"""
    import asyncio

    async def dummy_app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    mw = RateLimitMiddleware(dummy_app, default_per_min=2, trust_proxy=True)

    async def hit(
        peer: str,
        cf_ip: str | None = None,
        *,
        real_ip: str | None = None,
        xff: str | None = None,
    ) -> int:
        statuses = []
        headers = []
        if cf_ip:
            headers.append((b"cf-connecting-ip", cf_ip.encode()))
        if real_ip:
            headers.append((b"x-real-ip", real_ip.encode()))
        if xff:
            headers.append((b"x-forwarded-for", xff.encode()))
        scope = {"type": "http", "path": "/api/daily/latest/overview", "client": (peer, 12345), "headers": headers}

        async def send(msg):
            if msg["type"] == "http.response.start":
                statuses.append(msg["status"])

        await mw(scope, lambda: None, send)
        return statuses[0]

    async def scenario():
        # 回环 Cloudflare Tunnel 下的访客 A 用满 2 次后第 3 次被 429，但访客 B 仍正常 200
        assert await hit("127.0.0.1", "198.51.100.1") == 200
        assert await hit("127.0.0.1", "198.51.100.1") == 200
        assert await hit("127.0.0.1", "198.51.100.1") == 429
        assert await hit("127.0.0.1", "198.51.100.2") == 200

        # 回环 Caddy 反代下（无 CF-Connecting-IP，仅覆写 X-Forwarded-For / X-Real-IP）按真实客户端 IP 独立分桶
        assert await hit("127.0.0.1", real_ip="203.0.113.10", xff="203.0.113.10") == 200
        assert await hit("127.0.0.1", real_ip="203.0.113.10", xff="203.0.113.10") == 200
        assert await hit("127.0.0.1", real_ip="203.0.113.10", xff="203.0.113.10") == 429
        assert await hit("127.0.0.1", real_ip="203.0.113.11", xff="203.0.113.11") == 200

        # 非回环直连攻击者每次换伪造 CF-Connecting-IP / X-Real-IP / X-Forwarded-For，仍共享同一个 peer 桶
        assert await hit("192.0.2.50", "10.0.0.1", real_ip="10.0.0.1", xff="10.0.0.1") == 200
        assert await hit("192.0.2.50", "10.0.0.2", real_ip="10.0.0.2", xff="10.0.0.2") == 200
        assert await hit("192.0.2.50", "10.0.0.3", real_ip="10.0.0.3", xff="10.0.0.3") == 429

    asyncio.run(scenario())


def test_daily_spa_routes_fallback(monkeypatch, tmp_path):
    """/daily 与 /daily/2026-12-24 浏览器直刷返回 SPA index.html，而非 404"""
    app = _make_app(monkeypatch, tmp_path, public_access_mode="public_daily")
    with TestClient(app) as client:
        for route in ("/daily", "/daily/2026-12-24"):
            r = client.get(route)
            assert r.status_code == 200
            assert "text/html" in r.headers["content-type"]


def test_settings_env_public_mode_and_trust_proxy(monkeypatch, tmp_path):
    monkeypatch.setenv("TRENDRADAR_ENV", "production")
    monkeypatch.setenv("TRENDRADAR_PUBLIC_ACCESS_MODE", "public_daily")
    monkeypatch.setenv("TRENDRADAR_TRUST_PROXY", "true")
    settings = load_web_settings(tmp_path)
    assert settings.env == "prod"
    assert settings.public_access_mode == "public_daily"
    assert settings.trust_proxy is True

    # production 同样关闭 /docs 与 /redoc
    prod_app = create_app(settings=WebSettings(project_root=tmp_path, output_root_override=tmp_path / "output", env="production"))
    with TestClient(prod_app) as prod_client:
        assert prod_client.get("/docs").status_code == 404
        assert prod_client.get("/redoc").status_code == 404

    monkeypatch.setenv("TRENDRADAR_PUBLIC_ACCESS_MODE", "invalid_mode")
    try:
        load_web_settings(tmp_path)
        assert False, "expected ValueError for invalid TRENDRADAR_PUBLIC_ACCESS_MODE"
    except ValueError as exc:
        assert "invalid_mode" in str(exc)
