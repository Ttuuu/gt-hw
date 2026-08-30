"""模型路由：逻辑模型名 → 上游通道；多路由（priority / weighted_round_robin）+ 能力路由 + 拒绝原因记录。"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field, replace

from ..core.errors import ErrorCode, GatewayError
from ..domain.model_profile import Channel, ModelProfile
from ..domain.modality import Modality
from ..domain.model_request import ModelNeeds, ThinkingMode
from .context import TokenEstimate
from .registry import Candidate, ModelRegistry


@dataclass
class ResolvedModel:
    requested_model: str
    resolved_model: str       # 当前通道的 upstream
    provider: str             # 当前通道的 provider
    profile: ModelProfile
    channels: list[Channel] = field(default_factory=list)  # 有序可用通道
    channel_index: int = 0
    candidates: list[Candidate] = field(default_factory=list)   # fallback 池（其他逻辑模型）
    ranked: list[str] = field(default_factory=list)
    rejection_log: list[dict[str, str]] = field(default_factory=list)
    degraded: bool = False  # 模态降级：目标模型无法处理请求模态，需剥离媒体后调用

    @property
    def channel(self) -> Channel:
        return self.channels[self.channel_index]

    def next_channel(self) -> "ResolvedModel | None":
        """同一逻辑模型的下一个通道（通道级 fallback，类 new-api 多渠道）。"""
        if self.channel_index + 1 < len(self.channels):
            ch = self.channels[self.channel_index + 1]
            return replace(self, channel_index=self.channel_index + 1,
                           resolved_model=ch.upstream_model, provider=ch.provider)
        return None


class ModelRouter:
    def __init__(self, registry: ModelRegistry):
        self.registry = registry
        self._rr_counters: dict[str, itertools.count] = {}

    def _ordered_channels(self, profile: ModelProfile) -> list[Channel]:
        """按 strategy 排序可用通道：priority=配置顺序；weighted_round_robin=加权轮询选主 + 其余顺序。"""
        viable = self.registry.viable_channels(profile)
        if profile.strategy == "weighted_round_robin" and viable:
            weighted = [ch for ch in viable for _ in range(ch.weight)]
            counter = self._rr_counters.setdefault(profile.logical_model, itertools.count())
            primary = weighted[next(counter) % len(weighted)]
            rest = [ch for ch in viable if (ch.provider, ch.upstream_model) != (primary.provider, primary.upstream_model)]
            return [primary, *rest]
        return viable

    @staticmethod
    def _channel_available_note(profile: ModelProfile) -> str | None:
        return None

    async def resolve(self, logical_model: str, needs: ModelNeeds, estimate: TokenEstimate | None = None,
                      pinned: bool = False) -> ResolvedModel:
        """逻辑模型名是平台接口（PPT6 Q3）。语义：
        - 命名模型逻辑层可用（能力/模态/思考/上下文）→ 从其多通道中选主通道，**不因"更便宜"替换模型**；
        - 命名模型全部通道不可用 → 未部署(adapter_unavailable)报错 / 不健康则能力路由到其他模型；
        - 命名模型被需求约束拒绝 → 能力路由到其他可用模型；
        - pinned=True → 锁定命名模型（其通道内仍可切换）。"""
        profile = self.registry.get(logical_model)
        if profile is None:
            raise GatewayError(ErrorCode.UNKNOWN_MODEL, f"unknown model: {logical_model}", http_status=404)

        pool = self.registry.match(needs, estimate)
        rejection_log = [
            {"candidate": c.profile.logical_model, "reason": c.rejection}
            for c in pool if c.rejection
        ]

        if pinned:
            rejection = self.registry.reject(profile, needs, estimate=None)
            if rejection is not None:
                raise GatewayError(
                    ErrorCode.NO_COMPATIBLE_MODEL,
                    f"pinned model {logical_model} cannot serve this request",
                    http_status=422,
                    details={"rejections": [{"candidate": logical_model, "reason": rejection}]},
                )
            return self._build(logical_model, profile, pool, rejection_log, needs, estimate)

        # 逻辑层全维度检查（含上下文）
        named_rejection = self.registry.reject(profile, needs, estimate)
        if named_rejection is None:
            channels = self._ordered_channels(profile)
            if not channels:
                # 全部通道不可用：未部署 → 明确报错；不健康 → 能力路由到有可用通道的健康模型
                if not self.registry.any_adapter_registered(profile):
                    raise GatewayError(
                        ErrorCode.NO_COMPATIBLE_MODEL,
                        f"model {logical_model} is not deployed (no adapter / api key configured)",
                        http_status=422,
                        details={"rejections": [{"candidate": logical_model, "reason": "adapter_unavailable"}]},
                    )
                viable_others = [
                    c for c in pool
                    if c.rejection is None
                    and c.profile.logical_model != logical_model
                    and self._ordered_channels(c.profile)
                ]
                if viable_others:
                    top = self.rank(viable_others, needs, estimate)[0]
                    return self._build(logical_model, top.profile, pool, rejection_log, needs, estimate)
                raise GatewayError(
                    ErrorCode.NO_COMPATIBLE_MODEL,
                    f"no healthy channel for model {logical_model}",
                    http_status=503,
                    details={"rejections": [{"candidate": logical_model, "reason": "provider_unhealthy"}]},
                )
            return self._build(logical_model, profile, pool, rejection_log, needs, estimate, channels=channels)
        # 部署不可用不能静默替换：明确报错，让调用方知道要配密钥
        if named_rejection == "adapter_unavailable":
            raise GatewayError(
                ErrorCode.NO_COMPATIBLE_MODEL,
                f"model {logical_model} is not deployed (no adapter / api key configured)",
                http_status=422,
                details={"rejections": [{"candidate": logical_model, "reason": "adapter_unavailable"}]},
            )
        # 需求约束拒绝（模态/思考/能力/上下文）→ 能力路由
        viable = [c for c in pool if c.rejection is None and c.profile.logical_model != logical_model]
        if not viable:
            raise GatewayError(
                ErrorCode.NO_COMPATIBLE_MODEL,
                f"no compatible model for service {logical_model}",
                http_status=422,
                details={"rejections": rejection_log},
            )
        top = self.rank(viable, needs, estimate)[0]
        return self._build(logical_model, top.profile, pool, rejection_log, needs, estimate)

    def _build(self, requested: str, profile: ModelProfile, pool: list[Candidate],
               rejection_log: list[dict[str, str]], needs: ModelNeeds,
               estimate: TokenEstimate | None, channels: list[Channel] | None = None,
               degraded: bool = False) -> ResolvedModel:
        channels = channels if channels is not None else self._ordered_channels(profile)
        if not channels:
            raise GatewayError(
                ErrorCode.NO_COMPATIBLE_MODEL,
                f"no healthy channel for model {profile.logical_model}",
                http_status=503,
            )
        primary = channels[0]
        ranked = [c.profile.logical_model for c in self.rank(
            [c for c in pool if c.rejection is None and c.profile.logical_model != profile.logical_model],
            needs, estimate)]
        return ResolvedModel(
            requested_model=requested,
            resolved_model=primary.upstream_model,
            provider=primary.provider,
            profile=profile,
            channels=channels,
            channel_index=0,
            candidates=pool,
            ranked=ranked,
            rejection_log=rejection_log,
            degraded=degraded,
        )

    def rank(self, candidates: list[Candidate], needs: ModelNeeds, estimate: TokenEstimate | None) -> list[Candidate]:
        """逻辑模型排序（PPT6 五节）：思考偏好 → 优先级 → 上下文头寸(tiebreaker) → 成本。"""
        def key(c: Candidate) -> tuple:
            p = c.profile
            thinking_score = 0
            if needs.thinking == ThinkingMode.PREFERRED:
                thinking_score = 1 if p.thinking.supported else 0
            headroom = 0
            if estimate is not None:
                headroom = p.context.max_input_tokens - estimate.input_tokens - p.context.recommended_headroom
            return (-thinking_score, -p.priority, -headroom, p.price.get("input", 0.0) + p.price.get("output", 0.0))
        return sorted(candidates, key=key)

    async def fallback(self, resolved: ResolvedModel, exclude_channel: Channel,
                       needs: ModelNeeds, estimate: TokenEstimate | None = None) -> ResolvedModel:
        """模型级 fallback：
        1) 完整能力匹配的候选（rejection=None）优先；
        2) 降级候选：仅因输入模态不匹配被拒、但能接收文本的模型（视觉模型不可达时，剥离图片降级到文本模型）。"""
        viable = [
            c for c in resolved.candidates
            if c.rejection is None
            and c.profile.logical_model != resolved.profile.logical_model
            and (c.profile.provider, c.profile.upstream_model) != (exclude_channel.provider, exclude_channel.upstream_model)
        ]
        if viable:
            top = self.rank(viable, needs, estimate)[0]
            return self._build(resolved.requested_model, top.profile, resolved.candidates, resolved.rejection_log, needs, estimate)
        degraded = [
            c for c in resolved.candidates
            if c.profile.logical_model != resolved.profile.logical_model
            and c.rejection is not None
            and c.rejection.startswith("modality_mismatch(input)")
            and Modality.TEXT in c.profile.input_modalities
            and (c.profile.provider, c.profile.upstream_model) != (exclude_channel.provider, exclude_channel.upstream_model)
        ]
        if degraded:
            top = self.rank(degraded, needs, estimate)[0]
            return self._build(resolved.requested_model, top.profile, resolved.candidates, resolved.rejection_log,
                               needs, estimate, degraded=True)
        raise GatewayError(ErrorCode.NO_COMPATIBLE_MODEL, "no fallback model available", http_status=422)
