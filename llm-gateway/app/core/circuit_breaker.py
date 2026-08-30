"""熔断器：每 Provider 一个；OPEN 时路由跳过该候选。"""
from __future__ import annotations

import time
from enum import Enum


class BreakerState(str, Enum):
    CLOSED = "closed"
    OPEN = "open"


class CircuitBreaker:
    def __init__(
        self,
        threshold: int = 3,
        open_timeout: float = 30.0,
        clock=time.monotonic,
    ):
        self.threshold = threshold
        self.open_timeout = open_timeout
        self._clock = clock
        self._failures = 0
        self._opened_at: float | None = None

    def record_success(self) -> None:
        self._failures = 0
        self._opened_at = None

    def record_failure(self) -> None:
        self._failures += 1
        if self._failures >= self.threshold:
            self._opened_at = self._clock()

    def state(self) -> BreakerState:
        if self._opened_at is not None:
            if self._clock() - self._opened_at >= self.open_timeout:
                # 半开探测：路由会重试该 provider
                self._opened_at = None
                self._failures = 0
                return BreakerState.CLOSED
            return BreakerState.OPEN
        return BreakerState.CLOSED

    def is_available(self) -> bool:
        return self.state() == BreakerState.CLOSED
