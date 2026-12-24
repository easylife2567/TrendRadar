"""
每日热点全景聚合端点（D1 薄壳原则：查询与聚合逻辑全部位于 mcp_server/tools/daily_digest.py）

- GET /api/daily/{date}/overview
  支持 YYYY-MM-DD 或 latest（自动解析到最新有数据日期），无数据返回 404 DATE_NOT_FOUND。
  限流归入 /api/daily/* 常规档位（60 req/min），避免撞上 /api/analytics/* 的 10 req/min。
  缓存分层：当日 300s，历史日期 3600s。
  AI 深度分析 JSON 与旧静态报告链接实时读取，确保新窗口落盘立即可见且不改写缓存对象。
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query

from trendradar.ai.persistence import load_ai_analysis_snapshot

from ..cache import cached_call, ttl_for
from ..envelope import ok, unwrap_tool_result
from ..errors import ApiError
from ..settings import WebSettings
from ..tools_registry import get_read_tools
from .deps import get_settings, validate_date_string
from .reports import find_legacy_report

router = APIRouter(tags=["daily"])

_LATEST_ALIAS = "latest"


@router.get("/daily/{date}/overview", summary="单日热点全景聚合数据（含 AI 研判与采集健康）")
def get_daily_overview(
    date: str,
    top_events: int = Query(20, ge=5, le=50),
    top_timeline: int = Query(8, ge=3, le=12),
    settings: WebSettings = Depends(get_settings),
):
    tools = get_read_tools(str(settings.project_root), str(settings.output_root))
    digest = tools["daily_digest"]

    if date == _LATEST_ALIAS:
        resolved_date = digest.resolve_target_date(_LATEST_ALIAS)
        if not resolved_date:
            raise ApiError(404, "DATE_NOT_FOUND", "暂无可用的历史数据日期")
    else:
        resolved_date = validate_date_string(date, "date")

    is_today = resolved_date == datetime.now().strftime("%Y-%m-%d")
    namespace = "daily.overview_today" if is_today else "daily.overview_history"

    def produce():
        return unwrap_tool_result(
            digest.get_daily_overview(
                date=resolved_date,
                top_events=top_events,
                top_timeline=top_timeline,
            )
        )

    params = {
        "output_root": str(settings.output_root),
        "date": resolved_date,
        "top_events": top_events,
        "top_timeline": top_timeline,
    }
    base_data, cached = cached_call(
        namespace, params, ttl_for(settings, namespace), produce
    )

    ai_analysis = load_ai_analysis_snapshot(settings.output_root, resolved_date)
    legacy_report = find_legacy_report(settings, resolved_date)
    payload = {
        **base_data,
        "ai_analysis": ai_analysis,
        "legacy_report": legacy_report,
        "access": {
            "public_access_mode": settings.public_access_mode,
            "readonly_public": settings.public_access_mode == "public_daily",
        },
    }
    return ok(payload, cached=cached)
