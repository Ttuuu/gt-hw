"""路由：逻辑模型名是平台接口，Router 按能力/模态/思考匹配具体模型（PPT6 Q3）；pinned 锁定单模型。"""
from __future__ import annotations

import pytest

from app.core.errors import ErrorCode, GatewayError
from app.domain.capabilities import Capability
from app.domain.modality import Modality
from app.domain.model_profile import Channel, ModelProfile
from app.domain.model_request import ModelNeeds, ThinkingMode
from app.services.context import ContextPlanner, TokenEstimate
from app.services.registry import ModelRegistry
from app.services.router import ModelRouter
from tests.conftest import make_profiles


def make_router() -> ModelRouter:
    return ModelRouter(ModelRegistry(make_profiles(), planner=ContextPlanner()))


def needs(**kw) -> ModelNeeds:
    defaults = dict(required_input_modalities=frozenset({Modality.TEXT}))
    defaults.update(kw)
    return ModelNeeds(**defaults)


async def test_resolve_happy_path_prefers_priority():
    r = make_router()
    resolved = await r.resolve("fast-chat", needs())
    assert resolved.requested_model == "fast-chat"
    assert resolved.resolved_model == "fast-chat"  # 默认需求下优先级最高


async def test_unknown_model():
    r = make_router()
    with pytest.raises(GatewayError) as ei:
        await r.resolve("nope", needs())
    assert ei.value.code == ErrorCode.UNKNOWN_MODEL


async def test_capability_routing_by_thinking():
    r = make_router()
    resolved = await r.resolve("fast-chat", needs(thinking=ThinkingMode.REQUIRED))
    assert resolved.resolved_model == "reasoner"  # fast-chat 不支持思考 → 路由到 reasoner
    reasons = {item["candidate"]: item["reason"] for item in resolved.rejection_log}
    assert "thinking_unsupported" in reasons["fast-chat"]


async def test_capability_routing_by_modality():
    r = make_router()
    resolved = await r.resolve("fast-chat", needs(required_input_modalities=frozenset({Modality.TEXT, Modality.IMAGE})))
    assert resolved.resolved_model == "vision"
    reasons = {item["candidate"]: item["reason"] for item in resolved.rejection_log}
    assert reasons["fast-chat"] == "modality_mismatch(input)"


async def test_no_viable_candidate_raises_with_rejections():
    r = make_router()
    # 同时要 thinking + structured_output：reasoner 缺结构化，fast-chat 缺思考 → 无候选
    n = needs(thinking=ThinkingMode.REQUIRED, capabilities=frozenset({Capability.STRUCTURED_OUTPUT}))
    with pytest.raises(GatewayError) as ei:
        await r.resolve("fast-chat", n)
    assert ei.value.code == ErrorCode.NO_COMPATIBLE_MODEL
    reasons = {item["candidate"]: item["reason"] for item in ei.value.details["rejections"]}
    assert "thinking_unsupported" in reasons["fast-chat"]
    assert "capability_missing" in reasons["reasoner"]


async def test_pinned_locks_model():
    r = make_router()
    with pytest.raises(GatewayError) as ei:
        await r.resolve("fast-chat", needs(thinking=ThinkingMode.REQUIRED), pinned=True)
    assert ei.value.code == ErrorCode.NO_COMPATIBLE_MODEL


async def test_pinned_ok_when_model_serves():
    r = make_router()
    resolved = await r.resolve("reasoner", needs(thinking=ThinkingMode.REQUIRED), pinned=True)
    assert resolved.resolved_model == "reasoner"


async def test_named_model_adapter_unavailable_errors():
    """部署不可用（无 Adapter/未配密钥）不能静默替换成别的模型 → 明确报错。"""
    reg = ModelRegistry(
        make_profiles(), planner=ContextPlanner(),
        channel_available=lambda provider, upstream: upstream != "reasoner",
    )
    r = ModelRouter(reg)
    with pytest.raises(GatewayError) as ei:
        await r.resolve("reasoner", needs())
    assert ei.value.code == ErrorCode.NO_COMPATIBLE_MODEL
    assert ei.value.details["rejections"][0]["reason"] == "adapter_unavailable"
    # 可用模型的能力路由不受影响
    resolved = await r.resolve("fast-chat", needs())
    assert resolved.resolved_model == "fast-chat"


async def test_named_available_model_not_replaced_by_cheaper():
    """命名模型可用时，不因"另一个更便宜/优先级更高"而静默替换（点名 deepseek-chat 就必须是它）。"""
    reg = ModelRegistry([
        ModelProfile(logical_model="expensive", provider="fake", upstream_model="expensive", priority=1),
        ModelProfile(logical_model="cheap", provider="fake", upstream_model="cheap", priority=99),
    ], planner=ContextPlanner())
    r = ModelRouter(reg)
    resolved = await r.resolve("expensive", needs())
    assert resolved.resolved_model == "expensive"
    assert resolved.profile.priority == 1


async def test_named_unhealthy_reroutes_to_healthy():
    """命名模型不健康（provider_unhealthy）→ 能力路由到健康模型（通道冗余）。"""
    reg = ModelRegistry(
        [
            ModelProfile(logical_model="a", provider="fake", upstream_model="a", priority=10),
            ModelProfile(logical_model="b", provider="fake", upstream_model="b", priority=5),
        ],
        planner=ContextPlanner(),
        channel_available=lambda p, u: True,
        channel_health=lambda p, u: False if u == "a" else True,
    )
    r = ModelRouter(reg)
    resolved = await r.resolve("a", needs())
    assert resolved.resolved_model == "b"


async def test_fallback_selects_next_viable():
    r = make_router()
    resolved = await r.resolve("fast-chat", needs())
    fb = await r.fallback(resolved, exclude_channel=resolved.channel, needs=needs())
    assert fb.resolved_model != "fast-chat"
    assert fb.resolved_model == "vision"  # 优先级 vision(8) > reasoner(5)


async def test_fallback_respects_estimate_headroom():
    r = make_router()
    # 输入 40k：fast-chat(32k) 与 tiny 上下文溢出；vision(128k)、reasoner(60k) 可用
    est = TokenEstimate(input_tokens=40000)
    resolved2 = await r.resolve("fast-chat", needs(), est)
    assert resolved2.resolved_model == "vision"
    fb = await r.fallback(resolved2, exclude_channel=resolved2.channel, needs=needs(), estimate=est)
    assert fb.resolved_model == "reasoner"


# ---------- 一逻辑模型多路由 + 加权轮询（参考 1-7 移植） ----------

def _multi_route_model() -> ModelProfile:
    return ModelProfile(
        logical_model="multi", provider="fakeA", upstream_model="chA",
        routes=(Channel(provider="fakeA", upstream_model="chA", weight=3),
                Channel(provider="fakeB", upstream_model="chB", weight=1)),
        strategy="weighted_round_robin",
    )


async def test_multi_route_priority_order():
    reg = ModelRegistry([_multi_route_model()], planner=ContextPlanner(),
                        channel_available=lambda p, u: True)
    r = ModelRouter(reg)
    resolved = await r.resolve("multi", needs())
    assert [c.upstream_model for c in resolved.channels] == ["chA", "chB"]
    assert resolved.resolved_model == "chA" or resolved.resolved_model == "chB"  # weighted 主通道
    nxt = resolved.next_channel()
    assert nxt is not None and nxt.resolved_model != resolved.resolved_model
    assert nxt.next_channel() is None  # 通道耗尽


async def test_multi_route_weighted_distribution():
    reg = ModelRegistry([_multi_route_model()], planner=ContextPlanner(),
                        channel_available=lambda p, u: True)
    r = ModelRouter(reg)
    counts = {"chA": 0, "chB": 0}
    for _ in range(400):
        resolved = await r.resolve("multi", needs())
        counts[resolved.resolved_model] += 1
    # weight 3:1 → chA 约 75%
    ratio = counts["chA"] / 400
    assert 0.65 <= ratio <= 0.85, counts


async def test_multi_route_channel_fallback_same_model(container, adapters):
    """通道级 fallback：主通道失败 → 同一逻辑模型的下一个通道（不换模型）。"""
    from dataclasses import replace

    from app.domain.messages import GatewayMessage
    from app.domain.model_request import GatewayRequest
    from app.domain.model_profile import Channel as Ch
    from app.domain.model_profile import ModelProfile as MP
    from app.services.adapters import FakeAdapter

    profile = MP(
        logical_model="dual", provider="fake", upstream_model="chA",
        routes=(Ch(provider="fake", upstream_model="chA"),
                Ch(provider="fake", upstream_model="chB")),
    )
    container.registry.register(profile)
    adapters[("fake", "chA")] = FakeAdapter(profile)
    adapters[("fake", "chB")] = FakeAdapter(profile)
    container.factory.register(profile, adapters[("fake", "chA")])
    chB_profile = replace(profile, provider="fake", upstream_model="chB")
    container.factory.register(chB_profile, adapters[("fake", "chB")])

    adapters[("fake", "chA")].set_behavior(
        error_sequence=[ErrorCode.PROVIDER_ERROR, ErrorCode.PROVIDER_ERROR, ErrorCode.PROVIDER_ERROR]
    )
    result = await container.gateway.chat(GatewayRequest(
        logical_model="dual",
        messages=[GatewayMessage(role="user", content="hi")],
        trace_id="trace-dual",
    ))
    assert result.resolved_model == "chB"          # 通道级 fallback，未换逻辑模型
    assert result.fallback_from == "fake/chA"
    assert result.requested_model == "dual"
