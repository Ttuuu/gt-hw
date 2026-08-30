"""限流：并发限制优先于 QPS（PPT6 Q11）；多副本需共享状态（Redis），此处为进程内实现。"""
from __future__ import annotations

import asyncio
import time

from .errors import ErrorCode, GatewayError


class RateLimiter:
    def __init__(self, max_concurrency: int = 16, max_qps: float = 100.0, clock=time.monotonic):
        self.max_concurrency = max_concurrency
        self.max_qps = max_qps
        self._clock = clock
        self._sem = asyncio.Semaphore(max_concurrency)
        self._lock = asyncio.Lock()
        self._tokens = max_qps
        self._last = clock()

    async def _refill(self) -> None:
        now = self._clock()
        elapsed = now - self._last
        self._tokens = min(self.max_qps, self._tokens + elapsed * self.max_qps)
        self._last = now

    async def acquire(self) -> None:
        """QPS 令牌桶 + 并发信号量，双限流。"""
        async with self._lock:
            await self._refill()
            if self._tokens < 1:
                raise GatewayError(ErrorCode.RATE_LIMITED, "qps limit exceeded", http_status=429)
            self._tokens -= 1
        await self._sem.acquire()

    def release(self) -> None:
        self._sem.release()

    async def __aenter__(self) -> "RateLimiter":
        await self.acquire()
        return self

    async def __aexit__(self, *exc) -> None:
        self.release()
