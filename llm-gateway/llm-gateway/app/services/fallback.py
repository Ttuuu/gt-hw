"""Fallback 禁令决策表：唯一的 fallback 闸门（2.7 节）。重试与 fallback 分离——重试=同一模型再来一次，fallback=换模型。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..core.errors import ErrorCode, Stage
from ..domain.model_request import FallbackPolicyEnum, ThinkingMode


@dataclass
class CallContext:
    error_code: ErrorCode | None = None
    stage: Stage | None = None
    has_first_content_delta: bool = False
    refusal: bool = False
    pinned: bool = False
    fallback_policy: FallbackPolicyEnum = FallbackPolicyEnum.AUTO
    tool_executed: bool = False
    response_committed: bool = False
    deadline_remaining_ms: float | None = None
    cost_budget_remaining: float | None = None
    fallback_count: int = 0
    fallback_max: int = 1
    thinking_required: bool = False
    reproducible: bool = False


@dataclass
class FallbackDecision:
    allow: bool
    reason: str | None = None


class FallbackPolicy:
    """硬禁止 → 条件禁止 → 资源性禁止 → 软约束。"""

    # 这些阶段的失败 fallback 救不了（认证/请求校验/路由/拒答/副作用/合规）
    NON_FALLBACKABLE_STAGES = {
        Stage.AUTH,
        Stage.REQUEST_VALIDATION,
        Stage.PROMPT,
        Stage.ROUTING,
        Stage.CONTENT_REFUSAL,
        Stage.SIDE_EFFECT,
        Stage.COMPLIANCE,
        Stage.OUTPUT_VALIDATION,  # 输出校验走 Repair Loop，不换模型
        Stage.OUTPUT_BUDGET,      # 截断走预算调整，不换模型
    }

    def should_fallback(self, ctx: CallContext) -> FallbackDecision:
        # --- 硬禁止 ---
        if ctx.refusal or ctx.error_code == ErrorCode.REFUSAL:
            return FallbackDecision(False, "refusal_bypass")
        if ctx.pinned or ctx.fallback_policy == FallbackPolicyEnum.NONE:
            return FallbackDecision(False, "pinned_model")
        if ctx.has_first_content_delta:
            return FallbackDecision(False, "first_content_delta_emitted")
        if ctx.tool_executed:
            return FallbackDecision(False, "tool_side_effect")
        if ctx.response_committed:
            return FallbackDecision(False, "response_committed")
        if ctx.reproducible:
            return FallbackDecision(False, "reproducible_eval")
        if ctx.stage in self.NON_FALLBACKABLE_STAGES:
            return FallbackDecision(False, f"stage_not_fallbackable:{ctx.stage.value}")
        if ctx.fallback_policy == FallbackPolicyEnum.SAME_TIER and ctx.thinking_required:
            # 条件禁止：SAME_TIER 时仅同约束集内（Router 保证思考模型），此处允许但标记约束
            return FallbackDecision(True, "same_tier")
        # --- 资源性禁止 ---
        if ctx.deadline_remaining_ms is not None and ctx.deadline_remaining_ms <= 0:
            return FallbackDecision(False, "deadline_exceeded")
        if ctx.cost_budget_remaining is not None and ctx.cost_budget_remaining <= 0:
            return FallbackDecision(False, "budget_exhausted")
        if ctx.fallback_count >= ctx.fallback_max:
            return FallbackDecision(False, "fallback_cascade_limit")
        return FallbackDecision(True, None)
