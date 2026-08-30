"""统一结果：requested_model/resolved_model 双保留；reasoning 与 content 分离；用量分项。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class FinishReason:
    STOP = "stop"
    LENGTH = "length"
    CONTENT_FILTER = "content_filter"
    TOOL_CALLS = "tool_calls"
    ERROR = "error"


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    reasoning_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens + self.cached_tokens + self.reasoning_tokens

    def cost(self, price: dict[str, float]) -> float:
        """按每 1M token 分项定价估算成本（cached/reasoning 独立单价）。"""
        return (
            self.input_tokens * price.get("input", 0.0)
            + self.output_tokens * price.get("output", 0.0)
            + self.cached_tokens * price.get("cached", 0.0)
            + self.reasoning_tokens * price.get("reasoning", 0.0)
        ) / 1_000_000

    def to_dict(self) -> dict[str, int]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cached_tokens": self.cached_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "total_tokens": self.total_tokens,
        }


@dataclass
class GatewayResult:
    requested_model: str
    resolved_model: str
    provider: str
    content: str = ""
    reasoning: str | None = None
    finish_reason: str = FinishReason.STOP
    usage: Usage = field(default_factory=Usage)
    validation_status: str = "ok"  # ok / ok_after_repair / n/a
    attempts: int = 1
    retries: int = 0
    fallback_from: str | None = None
    degraded: bool = False  # 模态降级：视觉模型不可达 → 剥离图片用文本模型回答
    cost: float = 0.0
    latency_ms: float = 0.0
    ttft_ms: float | None = None
    error_code: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "requested_model": self.requested_model,
            "resolved_model": self.resolved_model,
            "provider": self.provider,
            "content": self.content,
            "reasoning": self.reasoning,
            "finish_reason": self.finish_reason,
            "usage": {
                "input_tokens": self.usage.input_tokens,
                "output_tokens": self.usage.output_tokens,
                "cached_tokens": self.usage.cached_tokens,
                "reasoning_tokens": self.usage.reasoning_tokens,
                "total_tokens": self.usage.total_tokens,
            },
            "validation_status": self.validation_status,
            "attempts": self.attempts,
            "retries": self.retries,
            "fallback_from": self.fallback_from,
            "degraded": self.degraded,
            "cost": self.cost,
            "latency_ms": self.latency_ms,
            "ttft_ms": self.ttft_ms,
            "error_code": self.error_code,
        }
