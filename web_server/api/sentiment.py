"""Asynchronous, persisted sentiment analysis API."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from mcp_server.services.cache_service import get_cache, make_cache_key

from ..ai_runner import AiDailyLimitExceeded, AiRunner, prompt_hash
from ..auth import require_api_key
from ..cache import cached_call, ttl_for
from ..envelope import ok
from ..errors import ApiError, api_error_from_tool_error
from ..sentiment_store import SentimentStore
from ..settings import WebSettings
from ..tools_registry import get_read_tools
from ..web_db import WebDatabase
from .deps import get_settings, get_web_db, resolve_range
from .news import _parse_platforms

router = APIRouter(tags=["sentiment"])

_RUN_TTL = 6 * 3600
_DEFAULT_DAILY_LIMIT = 50
_MAX_WINDOW_DAYS = 90
_JSON_CONTRACT = """请严格按以下 JSON 结构输出分析结果：
{
  "distribution": {"positive": <正面新闻条数>, "negative": <负面新闻条数>, "neutral": <中性新闻条数>},
  "platform_breakdown": [
    {"platform": "<平台名>", "positive": <n>, "negative": <n>, "neutral": <n>}
  ],
  "summary": "<整体情感趋势总结，1-3 句>",
  "positive_samples": ["<正面代表标题>", "..."],
  "negative_samples": ["<负面代表标题>", "..."]
}"""

_runner: AiRunner | None = None
_run_semaphore = asyncio.Semaphore(1)
_background_tasks: set[asyncio.Task] = set()


def _get_runner(settings: WebSettings) -> AiRunner:
    global _runner
    if _runner is None:
        import os

        try:
            limit = int(os.environ.get("TRENDRADAR_SENTIMENT_DAILY_LIMIT", "") or _DEFAULT_DAILY_LIMIT)
        except ValueError:
            limit = _DEFAULT_DAILY_LIMIT
        _runner = AiRunner(str(settings.project_root), max_daily=limit)
    return _runner


def _unwrap_full(result) -> dict:
    if not isinstance(result, dict) or result.get("success") is False:
        raise api_error_from_tool_error((result or {}).get("error") or {})
    return result


def _resolve_dates(range_expr: str | None, start: str | None, end: str | None) -> tuple[str, str]:
    date_range = resolve_range(range_expr, start, end)
    if date_range is None:
        today = datetime.now().strftime("%Y-%m-%d")
        return today, today
    return date_range["start"], date_range["end"]


@router.get("/analytics/sentiment/prompt", summary="情感分析提示词生成（不执行 AI）")
def sentiment_prompt(
    topic: str | None = Query(None, max_length=100),
    platforms: str | None = Query(None),
    range: str | None = Query(None, alias="range"),
    start: str | None = Query(None),
    end: str | None = Query(None),
    limit: int = Query(50, ge=1, le=100),
    settings: WebSettings = Depends(get_settings),
):
    date_start, date_end = _resolve_dates(range, start, end)
    date_range = resolve_range(range, start, end)
    platform_list = _parse_platforms(platforms)
    tools = get_read_tools(str(settings.project_root), str(settings.output_root))

    def produce():
        result = _unwrap_full(
            tools["analytics"].analyze_sentiment(
                topic=topic or None,
                platforms=platform_list or None,
                date_range=date_range,
                limit=limit,
            )
        )
        return {
            "summary": result.get("summary", {}),
            "ai_prompt": result.get("ai_prompt", ""),
            "news": result.get("data", []),
            "usage_note": result.get("usage_note", ""),
        }

    params = {
        "topic": topic or "",
        "platforms": platform_list,
        "date_start": date_start,
        "date_end": date_end,
        "limit": limit,
    }
    data, cached = cached_call(
        "sentiment.prompt", params, ttl_for(settings, "sentiment.prompt"), produce
    )
    return ok(data, cached=cached)


class _RunBody(BaseModel):
    topic: str | None = Field(None, max_length=100)
    platforms: list[str] | None = None
    range: str | None = Field(None, max_length=50)
    start: str | None = None
    end: str | None = None
    limit: int = Field(50, ge=1, le=100)


async def _execute_sentiment(
    *,
    db: WebDatabase,
    task_id: str,
    settings: WebSettings,
    prompt: str,
    cache_key: str,
    result_context: dict,
    summary: dict,
) -> None:
    if not db.start(task_id):
        return
    runner = _get_runner(settings)
    try:
        async with _run_semaphore:
            parsed = await asyncio.to_thread(runner.run_json, prompt, _JSON_CONTRACT, None)
            model = runner.model_name()
        data = {
            **result_context,
            "model": model,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "result": parsed,
            "summary": summary,
        }
        await asyncio.to_thread(
            SentimentStore(settings.output_root).save,
            date_end=date.fromisoformat(result_context["date_end"]),
            topic=result_context["topic"],
            date_start=result_context["date_start"],
            date_end_str=result_context["date_end"],
            platforms=result_context["platforms"],
            prompt_hash=result_context["prompt_hash"],
            result=parsed,
            model=model,
        )
        get_cache().set(cache_key, data)
        db.succeed(task_id, data)
    except AiDailyLimitExceeded as exc:
        db.fail(task_id, "RATE_LIMITED", exc)
    except ApiError as exc:
        db.fail(task_id, exc.code, exc.message)
    except Exception as exc:
        db.fail(task_id, "AI_EXECUTION_FAILED", exc)


@router.post(
    "/analytics/sentiment/run",
    summary="执行异步 AI 情感分析",
    dependencies=[Depends(require_api_key)],
)
async def sentiment_run(
    body: _RunBody | None = None,
    settings: WebSettings = Depends(get_settings),
    db: WebDatabase = Depends(get_web_db),
):
    payload = body or _RunBody()
    date_start, date_end = _resolve_dates(payload.range, payload.start, payload.end)
    date_range = resolve_range(payload.range, payload.start, payload.end)
    platforms_str = ",".join(sorted(payload.platforms)) if payload.platforms else ""
    topic = payload.topic or ""
    tools = get_read_tools(str(settings.project_root), str(settings.output_root))

    analysis = await asyncio.to_thread(
        lambda: _unwrap_full(
            tools["analytics"].analyze_sentiment(
                topic=topic or None,
                platforms=payload.platforms or None,
                date_range=date_range,
                limit=payload.limit,
            )
        )
    )
    prompt = analysis.get("ai_prompt", "")
    ph = prompt_hash(prompt)
    summary = analysis.get("summary", {})
    cache_params = {
        "topic": topic,
        "date_start": date_start,
        "date_end": date_end,
        "platforms": platforms_str,
        "prompt_hash": ph,
    }
    cache_key = make_cache_key("sentiment.run", **cache_params)
    cache = get_cache()

    def build_data(stored: dict) -> dict:
        return {
            **cache_params,
            "model": stored["model"],
            "created_at": stored["created_at"],
            "result": stored["result"],
            "summary": summary,
        }

    hit = cache.get(cache_key, ttl=_RUN_TTL)
    if hit is not None:
        return ok(hit, cached=True)
    stored = await asyncio.to_thread(
        SentimentStore(settings.output_root).find,
        date_end=date.fromisoformat(date_end),
        topic=topic,
        date_start=date_start,
        date_end_str=date_end,
        platforms=platforms_str,
        prompt_hash=ph,
    )
    if stored:
        data = build_data(stored)
        cache.set(cache_key, data)
        return ok(data, cached=True)

    job = db.create_job("sentiment", {**cache_params, "limit": payload.limit})
    task = asyncio.create_task(
        _execute_sentiment(
            db=db,
            task_id=job["task_id"],
            settings=settings,
            prompt=prompt,
            cache_key=cache_key,
            result_context=cache_params,
            summary=summary,
        )
    )
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return JSONResponse(status_code=202, content=ok({"task_id": job["task_id"], "status": "queued"}))


@router.get("/analytics/sentiment/tasks/{task_id}", summary="查询情感任务状态")
def sentiment_task(task_id: str, db: WebDatabase = Depends(get_web_db)):
    job = db.get_job(task_id)
    if not job or job["kind"] != "sentiment":
        raise ApiError(404, "NOT_FOUND", "任务不存在")
    return ok(job)


@router.get("/analytics/sentiment/results", summary="情感分析历史结果")
def sentiment_results(
    topic: str | None = Query(None, max_length=100),
    range: str | None = Query(None, alias="range"),
    start: str | None = Query(None),
    end: str | None = Query(None),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    settings: WebSettings = Depends(get_settings),
):
    if range or start or end:
        date_start, date_end = _resolve_dates(range, start, end)
    else:
        today = datetime.now().date()
        date_start = (today - timedelta(days=6)).isoformat()
        date_end = today.isoformat()
    d_start = date.fromisoformat(date_start)
    d_end = date.fromisoformat(date_end)
    if (d_end - d_start).days > _MAX_WINDOW_DAYS:
        date_start = (d_end - timedelta(days=_MAX_WINDOW_DAYS)).isoformat()

    def produce():
        rows = SentimentStore(settings.output_root).query(
            topic=topic or None,
            date_start=date_start,
            date_end=date_end,
            limit=limit,
            offset=offset,
        )
        return {"results": rows, "count": len(rows), "offset": offset}

    params = {
        "topic": topic or "",
        "date_start": date_start,
        "date_end": date_end,
        "limit": limit,
        "offset": offset,
    }
    data, cached = cached_call(
        "sentiment.results", params, ttl_for(settings, "sentiment.results"), produce
    )
    return ok(data, cached=cached)
