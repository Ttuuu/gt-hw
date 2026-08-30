"""主动健康探测（new-api 风格）：定时向上游发一个短请求，失败则标记不可用并影响路由。"""
from __future__ import annotations

import asyncio
import time
from typing import Any

from ..domain.model_profile import ModelProfile
from .adapters import ProviderAdapter, ProviderFactory


class HealthChecker:
    """周期性对每个已注册 Adapter 发探测请求（ping），更新 availability 状态。
    路由的健康维度 = 熔断器（被动计数） + 主动探测（主动短请求），二者互补。"""

    def __init__(
        self,
        factory: ProviderFactory,
        *,
        interval: float = 30.0,
        timeout: float = 5.0,
        sleep=asyncio.sleep,
    ):
        self.factory = factory
        self.interval = interval
        self.timeout = timeout
        self._sleep = sleep
        self.status: dict[tuple[str, str], bool] = {}  # (provider, upstream_model) -> healthy
        self.last_probe_at: dict[tuple[str, str], float] = {}

    async def probe(self, adapter: ProviderAdapter) -> bool:
        """对单个 Adapter 发短请求（max_tokens=1 级别），返回是否健康。"""
        try:
            ok = await asyncio.wait_for(adapter.ping(), self.timeout)
        except Exception:  # noqa: BLE001 探测失败即不健康
            ok = False
        key = (adapter.profile.provider, adapter.profile.upstream_model)
        self.status[key] = bool(ok)
        self.last_probe_at[key] = time.monotonic()
        return self.status[key]

    async def probe_all(self) -> dict[tuple[str, str], bool]:
        results: dict[tuple[str, str], bool] = {}
        for profile, adapter in self.factory.all():
            results[(profile.provider, profile.upstream_model)] = await self.probe(adapter)
        return results

    async def probe_profile(self, profile: ModelProfile) -> bool:
        """按模型档案探测（管理接口用：new-api 的"测试渠道"按钮语义）。"""
        adapter = self.factory.get(profile)
        return await self.probe(adapter)

    def is_healthy(self, profile: ModelProfile) -> bool | None:
        """None=尚未探测（不拦截）；True/False=健康/不健康。"""
        return self.status.get((profile.provider, profile.upstream_model))

    def is_channel(self, provider: str, upstream: str) -> bool | None:
        """通道级健康（多路由用）：None=尚未探测；False=不健康。"""
        return self.status.get((provider, upstream))

    async def run_forever(self) -> None:
        while True:
            try:
                await self.probe_all()
            except Exception:  # noqa: BLE001 单轮探测失败不中断循环
                pass
            await self._sleep(self.interval)
