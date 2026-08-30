"""上下文预算：倒序裁剪保留最近 + system/user 常驻 + 输出预留（1.2 章 14-15）。"""
from __future__ import annotations

from app.domain.messages import GatewayMessage
from app.domain.model_request import ModelNeeds
from app.services.context import ContextPlanner, TokenEstimate
from tests.conftest import make_profiles


def planner() -> ContextPlanner:
    return ContextPlanner()


def test_trim_keeps_recent_within_budget():
    # 估算：每 100 字符 ≈ 25 token；history[i] 为 100*(i+1) 字符
    history = [GatewayMessage(role="user", content="m" * 100 * i) for i in range(1, 6)]
    kept = planner().trim(history, budget_tokens=150)
    # 倒序：history[4]（500字符≈125 token）先入 → 再加 history[3]（400字符≈100 token）超预算 → 停
    assert kept == [history[4]]


def test_trim_system_user_stay_by_caller():
    # trim 只处理 history；system/user 常驻由调用方拼装（此处验证顺序保持）
    history = [GatewayMessage(role="assistant", content="a"), GatewayMessage(role="user", content="b")]
    kept = planner().trim(history, budget_tokens=1000)
    assert [m.role for m in kept] == ["assistant", "user"]


def test_plan_overflow_for_tiny():
    tiny = make_profiles()[3]
    plan = planner().plan(tiny, TokenEstimate(input_tokens=2000), ModelNeeds())
    assert not plan.fits
    assert plan.overflow_by == 1000


def test_plan_fits_and_output_budget_reserves_headroom():
    fast = make_profiles()[0]  # 32000 / 4096 / headroom 1024
    plan = planner().plan(fast, TokenEstimate(input_tokens=8000), ModelNeeds(max_output_tokens=4096))
    assert plan.fits
    # 输出预算 = min(4096, 4096, 32000-8000-1024=22976) = 4096
    assert plan.output_budget == 4096


def test_input_and_output_share_window():
    fast = make_profiles()[0]
    # 输入 30000 → 可用输出 = 32000-30000-1024 = 976
    plan = planner().plan(fast, TokenEstimate(input_tokens=30000), ModelNeeds(max_output_tokens=4096))
    assert plan.fits
    assert plan.output_budget == 976


def test_estimate_messages_counts_rendered_and_messages():
    p = planner()
    est = p.estimate("system prompt", [GatewayMessage(role="user", content="hello world")])
    assert est.input_tokens > 0
