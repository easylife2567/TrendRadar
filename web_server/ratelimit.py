"""
限流中间件（design/06 §2：应用层令牌桶，与边缘/反代限流冗余，防直接打源站）

实现为纯 ASGI 中间件（不用 BaseHTTPMiddleware）：不缓冲响应体，兼容 P4 SSE 流式响应。

策略（design/03 §3）：
- /api/analytics/*  10 req/min（慢端点，防雪崩）
- 其余 /api/*       60 req/min
- 非 /api/* 路径（静态资源、/docs）不限流

客户端标识：仅当显式开启 TRENDRADAR_TRUST_PROXY 且直连对端为本机回环
（127.0.0.1 / ::1，如本机 Caddy 反向代理或 Cloudflare Tunnel）时，按
CF-Connecting-IP > X-Real-IP > X-Forwarded-For 首跳提取真实访客 IP；
非回环直连来源一律回落 socket 对端地址，防客户端伪造代理头绕过限流。

护栏均为进程内存实现——v1 明确单进程部署（systemd unit 不加 workers）。
"""

from __future__ import annotations

import json
import time
from threading import Lock

ANALYTICS_PER_MIN = 10
DEFAULT_PER_MIN = 60
_BUCKET_STALE_SECONDS = 600  # 桶空闲超时回收，防长期运行下 dict 无界增长


class TokenBucket:
    """令牌桶（线程安全）"""

    def __init__(self, per_minute: int):
        self.capacity = float(per_minute)
        self.tokens = float(per_minute)
        self.refill_rate = per_minute / 60.0
        self.updated = time.monotonic()
        self.lock = Lock()

    def acquire(self) -> bool:
        with self.lock:
            now = time.monotonic()
            self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.refill_rate)
            self.updated = now
            if self.tokens >= 1.0:
                self.tokens -= 1.0
                return True
            return False


_LOOPBACK_PEERS = frozenset({"127.0.0.1", "::1"})


def _client_ip(scope: dict, trust_proxy: bool) -> str:
    """
    提取限流用客户端 IP。

    仅当显式开启 trust_proxy 且直连对端是本机回环（127.0.0.1 / ::1）时，
    按 CF-Connecting-IP > X-Real-IP > X-Forwarded-For 首跳解析真实访客 IP；
    非回环直连来源绝不信任代理头，防伪造绕过限流。

    搭配本机 Caddy 反代时，Caddy 必须剥离客户端伪造的 CF-Connecting-IP，
    并用 {remote_host} 强制覆写 X-Forwarded-For 与 X-Real-IP。
    """
    client = scope.get("client")
    peer = client[0] if client else "unknown"
    if trust_proxy and peer in _LOOPBACK_PEERS:
        cf_ip = ""
        real_ip = ""
        xff_ip = ""
        for name, value in scope.get("headers") or []:
            lower = name.lower()
            if lower == b"cf-connecting-ip":
                cf_ip = value.decode("latin-1", errors="replace").strip()
            elif lower == b"x-real-ip":
                real_ip = value.decode("latin-1", errors="replace").strip()
            elif lower == b"x-forwarded-for":
                raw = value.decode("latin-1", errors="replace")
                xff_ip = raw.split(",", 1)[0].strip()
        if cf_ip:
            return cf_ip
        if real_ip:
            return real_ip
        if xff_ip:
            return xff_ip
    return peer


def _bucket_class(path: str) -> str:
    if path.startswith("/api/analytics/sentiment/tasks/"):
        return "default"
    return "analytics" if path.startswith("/api/analytics") else "default"


class RateLimitMiddleware:
    """纯 ASGI 限流中间件（外层先于认证执行：认证失败也消耗额度，防暴力猜 key）"""

    def __init__(self, app, host: str = "127.0.0.1",
                 analytics_per_min: int = ANALYTICS_PER_MIN,
                 default_per_min: int = DEFAULT_PER_MIN,
                 trust_proxy: bool = False):
        self.app = app
        self.host = host
        # 仅当显式开启 TRENDRADAR_TRUST_PROXY 且直连来源为本机回环时信任代理头
        self.trust_proxy = bool(trust_proxy)
        self.analytics_per_min = analytics_per_min
        self.default_per_min = default_per_min
        self._buckets: dict[tuple[str, str], TokenBucket] = {}
        self._lock = Lock()
        self._last_seen: dict[tuple[str, str], float] = {}

    def _get_bucket(self, ip: str, bucket_class: str) -> TokenBucket:
        key = (ip, bucket_class)
        now = time.monotonic()
        with self._lock:
            if len(self._buckets) > 10000:  # 周期回收空闲桶
                stale = [k for k, t in self._last_seen.items() if now - t > _BUCKET_STALE_SECONDS]
                for k in stale:
                    self._buckets.pop(k, None)
                    self._last_seen.pop(k, None)
            bucket = self._buckets.get(key)
            if bucket is None:
                per_min = self.analytics_per_min if bucket_class == "analytics" else self.default_per_min
                bucket = TokenBucket(per_min)
                self._buckets[key] = bucket
            self._last_seen[key] = now
            return bucket

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope.get("path", "").startswith("/api/"):
            await self.app(scope, receive, send)
            return

        ip = _client_ip(scope, self.trust_proxy)
        bucket = self._get_bucket(ip, _bucket_class(scope["path"]))

        if not bucket.acquire():
            body = json.dumps(
                {"success": False, "error": {"code": "RATE_LIMITED", "message": "请求过于频繁，请稍后重试"}},
                ensure_ascii=False,
            ).encode("utf-8")
            await send({
                "type": "http.response.start",
                "status": 429,
                "headers": [
                    (b"content-type", b"application/json; charset=utf-8"),
                    (b"retry-after", b"60"),
                ],
            })
            await send({"type": "http.response.body", "body": body})
            return

        await self.app(scope, receive, send)
