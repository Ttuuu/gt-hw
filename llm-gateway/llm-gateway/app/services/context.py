"""Token 估算（策略）与上下文规划（裁剪 / 输出预留）。生产应换目标模型 tokenizer。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from ..domain.messages import GatewayMessage
from ..domain.model_profile import ContextSpec, ModelProfile
from ..domain.model_request import ModelNeeds
from ..domain.result import Usage


class Estimator(Protocol):
    def estimate_text(self, text: str) -> int: ...

    def estimate_messages(self, rendered: str | None, messages: list[GatewayMessage]) -> int: ...


class CharHeuristicEstimator:
    """教学版字符启发式（1.2 章 15 页注明：生产必须基于目标模型 tokenizer）。"""

    def estimate_text(self, text: str) -> int:
        if not text:
            return 0
        cjk = sum(1 for ch in text if ord(ch) > 0x2E80)
        other = len(text) - cjk
        return max(1, cjk + other // 4)

    def estimate_messages(self, rendered: str | None, messages: list[GatewayMessage]) -> int:
        total = self.estimate_text(rendered or "")
        for msg in messages:
            total += self.estimate_text(msg.plain_text())
            if msg.tool_calls:
                total += 32
        return total


@dataclass
class TokenEstimate:
    input_tokens: int


@dataclass
class ContextPlan:
    fits: bool
    input_tokens: int
    output_budget: int
    overflow_by: int


class ContextPlanner:
    """上下文预算：裁剪保留最近 + system/user 常驻 + 为输出预留 token。"""

    def __init__(self, estimator: Estimator | None = None):
        self.estimator = estimator or CharHeuristicEstimator()

    def trim(self, history: list[GatewayMessage], budget_tokens: int) -> list[GatewayMessage]:
        """倒序扫描保留最近的消息，直到预算用尽（1.2 章 15 页算法）；system/user 常驻由调用方保证。"""
        kept: list[GatewayMessage] = []
        used = 0
        for msg in reversed(history):
            size = self.estimator.estimate_text(msg.plain_text())
            if used + size > budget_tokens and kept:
                break
            kept.append(msg)
            used += size
        return list(reversed(kept))

    def estimate(self, rendered: str | None, messages: list[GatewayMessage]) -> TokenEstimate:
        return TokenEstimate(self.estimator.estimate_messages(rendered, messages))

    def plan(self, profile: ModelProfile, estimate: TokenEstimate, needs: ModelNeeds) -> ContextPlan:
        spec: ContextSpec = profile.context
        input_tokens = estimate.input_tokens + (needs.context_budget or 0)
        overflow_by = max(0, input_tokens - spec.max_input_tokens)
        requested_out = needs.max_output_tokens or (profile.generation.max_tokens if profile.generation else None) or 1024
        # 输入与输出共同占用窗口：可用输出 = min(模型输出上限, 窗口 - 输入 - 预留)
        available = spec.max_input_tokens - input_tokens - spec.recommended_headroom
        output_budget = min(requested_out, spec.max_output_tokens, max(0, available))
        fits = overflow_by == 0 and output_budget >= 1
        return ContextPlan(fits=fits, input_tokens=input_tokens, output_budget=output_budget, overflow_by=overflow_by)
