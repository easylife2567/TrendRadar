# coding=utf-8
"""
AI 深度分析结果结构化落盘

将每次调度窗口产出的 AIAnalysisResult 原子写入：
    $TRENDRADAR_OUTPUT_ROOT/meta/ai_analysis/{YYYY-MM-DD}.json

支持当日多窗口记录（如 afternoon_peek / late_night），写入失败绝不中断主流程。
"""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from trendradar.ai.analyzer import AIAnalysisResult

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def resolve_ai_analysis_path(output_root: Path | str, date_str: str) -> Path:
    """解析当日 AI 深度分析快照路径"""
    if not _DATE_RE.match(date_str or ""):
        raise ValueError(f"非法日期格式: {date_str!r}")
    return Path(output_root) / "meta" / "ai_analysis" / f"{date_str}.json"


def serialize_ai_analysis_entry(
    result: AIAnalysisResult,
    *,
    period_key: str,
    period_name: Optional[str] = None,
    model: str = "",
    report_type: str = "",
    generated_at: Optional[str] = None,
) -> Dict[str, Any]:
    """将单次 AIAnalysisResult 序列化为可持久化字典（不含敏感配置或 API Key）"""
    ts = generated_at or datetime.now().isoformat(timespec="seconds")
    return {
        "period_key": period_key,
        "period_name": period_name or period_key,
        "generated_at": ts,
        "model": str(model or ""),
        "ai_mode": str(result.ai_mode or ""),
        "report_type": str(report_type or ""),
        "core_trends": str(result.core_trends or ""),
        "sentiment_controversy": str(result.sentiment_controversy or ""),
        "signals": str(result.signals or ""),
        "rss_insights": str(result.rss_insights or ""),
        "outlook_strategy": str(result.outlook_strategy or ""),
        "standalone_summaries": dict(result.standalone_summaries or {}),
        "stats": {
            "total_news": int(result.total_news or 0),
            "analyzed_news": int(result.analyzed_news or 0),
            "max_news_limit": int(result.max_news_limit or 0),
            "hotlist_count": int(result.hotlist_count or 0),
            "rss_count": int(result.rss_count or 0),
            "hotlist_analyzed": int(result.hotlist_analyzed or 0),
            "rss_analyzed": int(result.rss_analyzed or 0),
            "standalone_analyzed": int(result.standalone_analyzed or 0),
        },
        "include_rss": bool(result.include_rss),
        "include_standalone": bool(result.include_standalone),
        "warning": str(result.error or ""),
    }


def save_ai_analysis_result(
    output_root: Path | str,
    date_str: str,
    result: AIAnalysisResult,
    *,
    model: str = "",
    period_key: Optional[str] = None,
    period_name: Optional[str] = None,
    report_type: str = "",
    generated_at: Optional[str] = None,
) -> Path:
    """
    将 AI 深度分析结果结构化原子写入 meta/ai_analysis/{YYYY-MM-DD}.json。

    当日多窗口（如 afternoon_peek、late_night）共存于 periods 字典内，
    通过 latest_period 指向最新生成的窗口。
    """
    target = resolve_ai_analysis_path(output_root, date_str)
    target.parent.mkdir(parents=True, exist_ok=True)

    ts = generated_at or datetime.now().isoformat(timespec="seconds")
    resolved_key = (period_key or "").strip() or ts[11:16].replace(":", "-") or "default"

    existing_periods: Dict[str, Any] = {}
    if target.is_file():
        try:
            old_data = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(old_data, dict) and isinstance(old_data.get("periods"), dict):
                existing_periods = dict(old_data["periods"])
        except (OSError, ValueError, TypeError):
            existing_periods = {}

    entry = serialize_ai_analysis_entry(
        result,
        period_key=resolved_key,
        period_name=period_name,
        model=model,
        report_type=report_type,
        generated_at=ts,
    )
    existing_periods[resolved_key] = entry

    payload = {
        "schema_version": 1,
        "date": date_str,
        "latest_period": resolved_key,
        "updated_at": ts,
        "periods": existing_periods,
    }

    tmp_name = f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    tmp_path = target.with_name(tmp_name)
    encoded = json.dumps(payload, ensure_ascii=False, indent=2)
    try:
        with open(tmp_path, "w", encoding="utf-8") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise
    return target


def load_ai_analysis_snapshot(output_root: Path | str, date_str: str) -> Optional[Dict[str, Any]]:
    """
    读取当日 AI 深度分析快照（只读）。不存在或格式异常返回 None。
    """
    try:
        target = resolve_ai_analysis_path(output_root, date_str)
    except ValueError:
        return None
    if not target.is_file():
        return None
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    periods = data.get("periods")
    if not isinstance(periods, dict) or not periods:
        return None
    latest_key = data.get("latest_period")
    if latest_key not in periods:
        latest_key = sorted(
            periods.keys(),
            key=lambda k: str((periods.get(k) or {}).get("generated_at") or ""),
        )[-1]
    return {
        "schema_version": data.get("schema_version", 1),
        "date": data.get("date", date_str),
        "latest_period": latest_key,
        "updated_at": data.get("updated_at") or (periods[latest_key] or {}).get("generated_at", ""),
        "latest": periods[latest_key],
        "periods": periods,
    }
