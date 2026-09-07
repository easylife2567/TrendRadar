from __future__ import annotations

import time

import pytest

from web_server.api.deps import apply_offset, resolve_range, validate_date_string
from web_server.cache import cached_call
from web_server.envelope import ok, unwrap_tool_result
from web_server.errors import ApiError
from web_server.ratelimit import TokenBucket, _bucket_class


def test_envelope_and_tool_unwrap():
    assert ok([1])["success"] is True
    assert unwrap_tool_result({"success": True, "data": [1]}) == [1]
    assert unwrap_tool_result({"success": True, "summary": {"n": 1}}) == {"summary": {"n": 1}}
    with pytest.raises(ApiError):
        unwrap_tool_result({"success": False, "error": {"code": "INVALID_PARAMETER", "message": "bad"}})
    with pytest.raises(ApiError):
        unwrap_tool_result(None)


def test_date_and_pagination_helpers():
    assert validate_date_string("2026-01-02", "day") == "2026-01-02"
    with pytest.raises(ApiError):
        validate_date_string("yesterday", "day")
    assert resolve_range(start="2026-01-01", end="2026-01-02") == {
        "start": "2026-01-01",
        "end": "2026-01-02",
    }
    with pytest.raises(ApiError):
        resolve_range(start="2026-01-01")
    assert apply_offset([1, 2, 3], 1, 1) == [2]
    assert apply_offset({"items": [1, 2, 3], "count": 3}, 1, 1)["items"] == [2]
    assert apply_offset("unchanged", 1) == "unchanged"


def test_cache_and_rate_bucket():
    calls = []
    first, cached = cached_call("unit-test", {"unique": time.time_ns()}, 60, lambda: calls.append(1) or 42)
    assert first == 42 and cached is False and calls == [1]
    bucket = TokenBucket(1)
    assert bucket.acquire() is True
    assert bucket.acquire() is False
    assert _bucket_class("/api/analytics/sentiment/tasks/id") == "default"
    assert _bucket_class("/api/analytics/predict") == "analytics"
