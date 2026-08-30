"""模型注册表 + 三维过滤链（能力 → 模态 → 上下文 → 思考），拒绝原因持久化（PPT6 五节）。
可用性/健康是通道级（provider, upstream）概念，用于多路由通道筛选。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from ..core.circuit_breaker import CircuitBreaker
from ..domain.model_profile import Channel, ModelProfile
from ..domain.model_request import ModelNeeds, ThinkingMode
from .context import ContextPlanner, TokenEstimate


@dataclass
class Candidate:
    profile: ModelProfile
    rejection: str | None = None  # None=通过全部过滤；否则为拒绝原因（持久化、可回放）


class ModelRegistry:
    def __init__(
        self,
        profiles: list[ModelProfile] | None = None,
        breakers: dict[str, CircuitBreaker] | None = None,
        planner: ContextPlanner | None = None,
        channel_available: Callable[[str, str], bool] | None = None,
        channel_health: Callable[[str, str], bool | None] | None = None,
    ):
        self._models: dict[str, ModelProfile] = {}
        for p in profiles or []:
            self.register(p)
        self.breakers = breakers or {}
        self.planner = planner or ContextPlanner()
        self.channel_available = channel_available  # (provider, upstream) -> 是否有 Adapter
        self.channel_health = channel_health        # (provider, upstream) -> bool|None（None=未知不拦截）

    def register(self, profile: ModelProfile) -> None:
        self._models[profile.logical_model] = profile

    def get(self, logical_model: str) -> ModelProfile | None:
        return self._models.get(logical_model)

    def all(self) -> list[ModelProfile]:
        return list(self._models.values())

    # ---- 逻辑层过滤链（能力/模态/上下文/思考） ----

    def reject(self, profile: ModelProfile, needs: ModelNeeds, estimate: TokenEstimate | None) -> str | None:
        """对单个模型档案执行逻辑层过滤，返回拒绝原因（None=通过）。不含通道可用性/健康。"""
        # 1. 功能能力
        if needs.capabilities and not needs.capabilities.issubset(profile.capabilities):
            missing = ", ".join(sorted(c.value for c in needs.capabilities - profile.capabilities))
            return f"capability_missing({missing})"
        # 2. 模态
        if not needs.required_input_modalities.issubset(profile.input_modalities):
            return "modality_mismatch(input)"
        if needs.required_output_modality not in profile.output_modalities:
            return "modality_mismatch(output)"
        # 3. 上下文
        if estimate is not None:
            plan = self.planner.plan(profile, estimate, needs)
            if not plan.fits:
                return f"context_overflow(input={plan.input_tokens}/window={profile.context.max_input_tokens})"
        # 4. 思考
        thinking = profile.thinking
        if needs.thinking == ThinkingMode.REQUIRED and not thinking.supported:
            return "thinking_unsupported"
        if needs.thinking == ThinkingMode.FORBIDDEN and thinking.supported and not thinking.controllable:
            return "thinking_conflict"
        return None

    def match(self, needs: ModelNeeds, estimate: TokenEstimate | None = None) -> list[Candidate]:
        candidates: list[Candidate] = []
        for profile in self._models.values():
            rejection = self.reject(profile, needs, estimate)
            candidates.append(Candidate(profile=profile, rejection=rejection))
        return candidates

    # ---- 通道层（多路由） ----

    def channel_rejection(self, provider: str, upstream: str) -> str | None:
        """通道可用性：Adapter 未注册 / 探测不健康 / 熔断打开。"""
        if self.channel_available is not None and not self.channel_available(provider, upstream):
            return "adapter_unavailable"
        if self.channel_health is not None and self.channel_health(provider, upstream) is False:
            return "provider_unhealthy"
        breaker = self.breakers.get(provider)
        if breaker is not None and not breaker.is_available():
            return "circuit_open"
        return None

    def viable_channels(self, profile: ModelProfile) -> list[Channel]:
        """一个逻辑模型下的可用通道（按配置顺序）。"""
        return [ch for ch in profile.channels if self.channel_rejection(ch.provider, ch.upstream_model) is None]

    def any_adapter_registered(self, profile: ModelProfile) -> bool:
        """该逻辑模型的通道里是否至少有一个注册了 Adapter（用于区分"未部署"与"不健康"）。"""
        if self.channel_available is None:
            return True
        return any(self.channel_available(ch.provider, ch.upstream_model) for ch in profile.channels)
