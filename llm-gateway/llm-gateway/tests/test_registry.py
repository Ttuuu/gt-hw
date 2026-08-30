"""模型注册表三维过滤链：能力 / 模态 / 上下文 / 思考 / 健康，拒绝原因记录。"""
from __future__ import annotations

from app.core.circuit_breaker import CircuitBreaker
from app.domain.capabilities import Capability
from app.domain.modality import Modality
from app.domain.model_profile import ContextSpec, ModelProfile, ThinkingConfig
from app.domain.model_request import ModelNeeds, ThinkingMode
from app.services.context import ContextPlanner, TokenEstimate
from app.services.registry import ModelRegistry
from tests.conftest import make_profiles


def registry() -> ModelRegistry:
    return ModelRegistry(make_profiles(), planner=ContextPlanner())


def needs(**kw) -> ModelNeeds:
    defaults = dict(required_input_modalities=frozenset({Modality.TEXT}))
    defaults.update(kw)
    return ModelNeeds(**defaults)


def test_capability_filter():
    r = registry()
    n = needs(capabilities=frozenset({Capability.TOOL_CALLING}))
    cands = {c.profile.logical_model: c.rejection for c in r.match(n)}
    assert cands["fast-chat"] is None
    assert cands["reasoner"] is not None and "capability_missing" in cands["reasoner"]
    assert cands["tiny"] is not None and "capability_missing" in cands["tiny"]


def test_modality_filter():
    r = registry()
    n = needs(required_input_modalities=frozenset({Modality.TEXT, Modality.IMAGE}))
    cands = {c.profile.logical_model: c.rejection for c in r.match(n)}
    assert cands["vision"] is None
    assert "modality_mismatch" in cands["fast-chat"]


def test_context_filter():
    r = registry()
    n = needs()
    huge = TokenEstimate(input_tokens=100_000)
    cands = {c.profile.logical_model: c.rejection for c in r.match(n, huge)}
    assert "context_overflow" in cands["tiny"]
    assert "context_overflow" in cands["fast-chat"]  # 32k 窗口装不下 100k
    assert cands["vision"] is None                    # 128k 窗口能装下


def test_thinking_required_filter():
    r = registry()
    n = needs(thinking=ThinkingMode.REQUIRED)
    cands = {c.profile.logical_model: c.rejection for c in r.match(n)}
    assert cands["reasoner"] is None
    assert "thinking_unsupported" in cands["fast-chat"]


def test_thinking_forbidden_conflict():
    profiles = make_profiles() + [
        ModelProfile(
            logical_model="always-thinks", provider="fake", upstream_model="always-thinks",
            context=ContextSpec(32000, 4096),
            thinking=ThinkingConfig(supported=True, controllable=False, default_enabled=True),
        )
    ]
    r = ModelRegistry(profiles, planner=ContextPlanner())
    n = needs(thinking=ThinkingMode.FORBIDDEN)
    cands = {c.profile.logical_model: c.rejection for c in r.match(n)}
    assert "thinking_conflict" in cands["always-thinks"]      # 无法关闭思考
    assert cands["reasoner"] is None                          # controllable → 可关闭 → 通过


def test_channel_available_filters():
    """通道级：未注册 Adapter 的通道不可用（多路由筛选）。"""
    r = registry()
    r.channel_available = lambda provider, upstream: upstream != "vision"
    assert [c.upstream_model for c in r.viable_channels(r.get("vision"))] == []
    assert [c.upstream_model for c in r.viable_channels(r.get("fast-chat"))] == ["fast-chat"]


def test_channel_health_filters():
    r = registry()
    r.channel_health = lambda provider, upstream: False if upstream == "fast-chat" else None
    assert [c.upstream_model for c in r.viable_channels(r.get("fast-chat"))] == []
    assert [c.upstream_model for c in r.viable_channels(r.get("vision"))] == ["vision"]


def test_circuit_open_filters_channels():
    profiles = make_profiles()
    breaker = CircuitBreaker(threshold=1, clock=lambda: 0.0)
    breaker.record_failure()  # 打开
    r = ModelRegistry(profiles, breakers={"fake": breaker}, planner=ContextPlanner(),
                      channel_available=lambda p, u: True)
    for profile in profiles:
        assert r.viable_channels(profile) == []
        assert r.channel_rejection("fake", profile.upstream_model) == "circuit_open"


def test_reject_single_profile():
    r = registry()
    fast = r.get("fast-chat")
    assert r.reject(fast, needs(), None) is None
    n = needs(thinking=ThinkingMode.REQUIRED)
    assert r.reject(fast, n, None) == "thinking_unsupported"
