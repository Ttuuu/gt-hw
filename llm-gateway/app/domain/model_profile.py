"""模型注册档案：身份 + 模态 + 上下文 + 思考 + 能力 + 经济。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .capabilities import Capability
from .modality import Modality


@dataclass(frozen=True)
class ContextSpec:
    max_input_tokens: int
    max_output_tokens: int
    recommended_headroom: int = 0


@dataclass(frozen=True)
class ThinkingConfig:
    supported: bool = False
    controllable: bool = False
    default_enabled: bool = False
    budget_range: tuple[int, int] | None = None  # (min, max) reasoning tokens
    reasoning_streaming: bool = False

    def default_budget(self, fallback: int = 2048) -> int:
        if self.budget_range:
            return self.budget_range[1]
        return fallback


@dataclass(frozen=True)
class GenerationParams:
    """采样参数契约：一次只控制一个采样维度；thinking 模式可能不允许 temperature。"""
    temperature: float | None = None
    top_p: float | None = None
    max_tokens: int | None = None
    supports_temperature: bool = True


@dataclass(frozen=True)
class Channel:
    """一个逻辑模型下的一个上游通道（provider + upstream_model）。"""
    provider: str
    upstream_model: str
    weight: int = 1

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Channel":
        return cls(
            provider=d["provider"],
            upstream_model=d.get("upstream_model", d.get("model", d["provider"])),
            weight=int(d.get("weight", 1)),
        )


@dataclass(frozen=True)
class ModelProfile:
    logical_model: str
    provider: str
    upstream_model: str
    input_modalities: frozenset[Modality] = frozenset({Modality.TEXT})
    output_modalities: frozenset[Modality] = frozenset({Modality.TEXT})
    context: ContextSpec = ContextSpec(max_input_tokens=32000, max_output_tokens=4096)
    thinking: ThinkingConfig = field(default_factory=ThinkingConfig)
    capabilities: frozenset[Capability] = frozenset()
    priority: int = 10
    # 每 1M token 定价（分项：input/output/cached/reasoning）
    price: dict[str, float] = field(default_factory=lambda: {"input": 0.0, "output": 0.0, "cached": 0.0, "reasoning": 0.0})
    generation: GenerationParams | None = None
    # 一逻辑模型多路由（类 new-api 多渠道）：None = 单通道（provider/upstream_model）
    routes: tuple[Channel, ...] | None = None
    strategy: str = "priority"  # priority | weighted_round_robin

    @property
    def channels(self) -> tuple[Channel, ...]:
        if self.routes:
            return self.routes
        return (Channel(provider=self.provider, upstream_model=self.upstream_model),)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ModelProfile":
        def _mods(v: list[str]) -> frozenset[Modality]:
            return frozenset(Modality(x) for x in v)

        ctx = d.get("context", {})
        th = d.get("thinking", {})
        gen = d.get("generation")
        caps = frozenset(Capability(x) for x in d.get("capabilities", []))
        routes = (
            tuple(Channel.from_dict(r) for r in d["routes"])
            if d.get("routes")
            else None
        )
        provider = d.get("provider") or (routes[0].provider if routes else d["logical_model"])
        upstream_model = d.get("upstream_model") or (routes[0].upstream_model if routes else d["logical_model"])
        return cls(
            logical_model=d["logical_model"],
            provider=provider,
            upstream_model=upstream_model,
            input_modalities=_mods(d.get("input_modalities", ["text"])),
            output_modalities=_mods(d.get("output_modalities", ["text"])),
            context=ContextSpec(
                max_input_tokens=ctx.get("max_input_tokens", 32000),
                max_output_tokens=ctx.get("max_output_tokens", 4096),
                recommended_headroom=ctx.get("recommended_headroom", 0),
            ),
            thinking=ThinkingConfig(
                supported=th.get("supported", False),
                controllable=th.get("controllable", False),
                default_enabled=th.get("default_enabled", False),
                budget_range=tuple(th["budget_range"]) if th.get("budget_range") else None,
                reasoning_streaming=th.get("reasoning_streaming", False),
            ),
            capabilities=caps,
            priority=int(d.get("priority", 10)),
            price={k: float(v) for k, v in d.get("price", {}).items()},
            generation=GenerationParams(**gen) if gen else None,
            routes=routes,
            strategy=d.get("strategy", "priority"),
        )
