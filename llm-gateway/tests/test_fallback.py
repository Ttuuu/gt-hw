"""Fallback 禁令决策表（2.7 节）：硬禁止 / 条件禁止 / 资源性禁止 / 软约束。"""
from __future__ import annotations

from app.core.errors import ErrorCode, Stage
from app.domain.model_request import FallbackPolicyEnum, ThinkingMode
from app.services.fallback import CallContext, FallbackPolicy

policy = FallbackPolicy()


def ctx(**kw) -> CallContext:
    defaults = dict(error_code=ErrorCode.PROVIDER_ERROR, stage=Stage.CONNECTION)
    defaults.update(kw)
    return CallContext(**defaults)


def test_refusal_hard_block():
    d = policy.should_fallback(ctx(error_code=ErrorCode.REFUSAL, stage=Stage.CONTENT_REFUSAL))
    assert not d.allow and d.reason == "refusal_bypass"


def test_pinned_hard_block():
    d = policy.should_fallback(ctx(pinned=True))
    assert not d.allow and d.reason == "pinned_model"


def test_fallback_policy_none_hard_block():
    d = policy.should_fallback(ctx(fallback_policy=FallbackPolicyEnum.NONE))
    assert not d.allow and d.reason == "pinned_model"


def test_first_content_delta_hard_block():
    d = policy.should_fallback(ctx(has_first_content_delta=True))
    assert not d.allow and d.reason == "first_content_delta_emitted"


def test_tool_executed_hard_block():
    d = policy.should_fallback(ctx(tool_executed=True))
    assert not d.allow and d.reason == "tool_side_effect"


def test_response_committed_hard_block():
    d = policy.should_fallback(ctx(response_committed=True))
    assert not d.allow and d.reason == "response_committed"


def test_reproducible_hard_block():
    d = policy.should_fallback(ctx(reproducible=True))
    assert not d.allow and d.reason == "reproducible_eval"


def test_non_fallbackable_stage_block():
    d = policy.should_fallback(ctx(error_code=ErrorCode.AUTH_ERROR, stage=Stage.AUTH))
    assert not d.allow


def test_deadline_block():
    d = policy.should_fallback(ctx(deadline_remaining_ms=0.0))
    assert not d.allow and d.reason == "deadline_exceeded"


def test_budget_block():
    d = policy.should_fallback(ctx(cost_budget_remaining=0.0))
    assert not d.allow and d.reason == "budget_exhausted"


def test_cascade_limit_block():
    d = policy.should_fallback(ctx(fallback_count=1, fallback_max=1))
    assert not d.allow and d.reason == "fallback_cascade_limit"


def test_transient_allowed():
    d = policy.should_fallback(ctx())
    assert d.allow and d.reason is None


def test_same_tier_thinking_allowed_with_constraint():
    d = policy.should_fallback(ctx(fallback_policy=FallbackPolicyEnum.SAME_TIER, thinking_required=True))
    assert d.allow and d.reason == "same_tier"
