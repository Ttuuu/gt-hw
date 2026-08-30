"""GatewayService 全场景：验收 1-6 + 三维路由 + 截断 + 上下文溢出。"""
from __future__ import annotations

import pytest

from app.core.errors import ErrorCode, GatewayError
from app.domain.capabilities import Capability
from app.domain.messages import GatewayMessage
from app.domain.model_request import GatewayRequest, ModelNeeds, ThinkingMode
from app.services.prompts import PromptBundle
from tests.conftest import get_adapter

SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["search_docs", "finish"]},
        "query": {"type": ["string", "null"]},
        "answer": {"type": ["string", "null"]},
    },
    "required": ["action", "query", "answer"],
    "additionalProperties": False,
}

BAD_JSON = '{"action": "bogus", "query": "q", "answer": "a"}'
GOOD_JSON = '{"action": "finish", "query": null, "answer": "ok"}'


def req(logical_model: str = "fast-chat", **kw) -> GatewayRequest:
    defaults = dict(
        messages=[GatewayMessage(role="user", content="task")],
        trace_id="trace-gw",
    )
    defaults.update(kw)
    return GatewayRequest(logical_model=logical_model, **defaults)


async def test_chat_happy_path(container):
    result = await container.gateway.chat(req())
    assert result.content.startswith("fake response from fast-chat")
    assert result.resolved_model == "fast-chat"
    assert result.requested_model == "fast-chat"
    assert result.validation_status == "ok"
    assert result.usage.output_tokens == 20


async def test_chat_trace_recorded(container, adapters):
    get_adapter(adapters, "fast-chat").set_behavior(reasoning="思考")
    result = await container.gateway.chat(req())
    calls = container.usage.query_trace("trace-gw")
    assert len(calls) == 1
    assert calls[0]["resolved_model"] == "fast-chat"
    assert calls[0]["status"] == "ok"
    assert calls[0]["reasoning_tokens"] == 0


async def test_unknown_model(container):
    with pytest.raises(GatewayError) as ei:
        await container.gateway.chat(req("nope"))
    assert ei.value.code == ErrorCode.UNKNOWN_MODEL


async def test_unknown_prompt_template(container):
    with pytest.raises(GatewayError) as ei:
        await container.gateway.chat(req(prompt_ref={"name": "nope", "version": "1.0.0", "variables": {}}))
    assert ei.value.code == ErrorCode.UNKNOWN_PROMPT_TEMPLATE


async def test_missing_prompt_variable(container, profiles):
    bundle = PromptBundle(
        name="kb", version="1.0.0",
        system_template="答：{{answer}}",
        input_schema={"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]},
    )
    container.prompts.registry.register(bundle)
    with pytest.raises(GatewayError) as ei:
        await container.gateway.chat(req(prompt_ref={"name": "kb", "version": "1.0.0", "variables": {}}))
    assert ei.value.code == ErrorCode.MISSING_PROMPT_VARIABLE


async def test_schema_validation_failed_after_repair(container, adapters):
    get_adapter(adapters, "fast-chat").set_behavior(content_sequence=[BAD_JSON, BAD_JSON, BAD_JSON])
    with pytest.raises(GatewayError) as ei:
        await container.gateway.chat(req(json_schema=SCHEMA))
    assert ei.value.code == ErrorCode.SCHEMA_VALIDATION_FAILED
    assert len(get_adapter(adapters, "fast-chat").calls) == 3  # 1 次原始 + 2 次修复


async def test_schema_repair_succeeds(container, adapters):
    ad = get_adapter(adapters, "fast-chat")
    ad.set_behavior(content_sequence=[BAD_JSON, GOOD_JSON])
    result = await container.gateway.chat(req(json_schema=SCHEMA))
    assert result.validation_status == "ok_after_repair"
    assert result.content == GOOD_JSON
    assert len(ad.calls) == 2


async def test_output_truncated_retried(container, adapters):
    ad = get_adapter(adapters, "fast-chat")
    ad.set_behavior(truncate_sequence=[True, False])
    result = await container.gateway.chat(req(max_tokens=10))
    assert result.retries == 1
    assert result.finish_reason != "length"


async def test_context_overflow_pinned(container):
    # pinned 锁定模型：tiny 窗口 1000 < 5000 token 输入 → CONTEXT_OVERFLOW
    huge = GatewayMessage(role="user", content="字" * 5000)
    with pytest.raises(GatewayError) as ei:
        await container.gateway.chat(req("tiny", messages=[huge], pinned=True))
    assert ei.value.code == ErrorCode.CONTEXT_OVERFLOW


async def test_capability_routing_away_from_overflow(container):
    # 非 pinned：tiny 溢出 → 按能力路由到大窗口模型（fast-chat 32k 可容纳 5000）
    huge = GatewayMessage(role="user", content="字" * 5000)
    result = await container.gateway.chat(req("tiny", messages=[huge]))
    assert result.resolved_model == "fast-chat"


async def test_all_models_overflow_no_candidate(container):
    # 输入 200k > 所有窗口（vision 128k 也溢出）→ 无候选，带 context_overflow 拒绝原因
    huge = GatewayMessage(role="user", content="字" * 200_000)
    with pytest.raises(GatewayError) as ei:
        await container.gateway.chat(req("tiny", messages=[huge]))
    assert ei.value.code == ErrorCode.NO_COMPATIBLE_MODEL
    reasons = [item["reason"] for item in ei.value.details["rejections"]]
    assert all("context_overflow" in r for r in reasons)


async def test_multimodal_routing_to_vision(container, adapters):
    message = GatewayMessage(role="user", content=[{"type": "image", "url": "http://x/y.png"}, {"type": "text", "text": "看图"}])
    result = await container.gateway.chat(req("fast-chat", messages=[message]))
    assert result.resolved_model == "vision"


async def test_thinking_required_routes_to_reasoner(container, adapters):
    result = await container.gateway.chat(req("fast-chat", thinking=ThinkingMode.REQUIRED))
    assert result.resolved_model == "reasoner"
    assert get_adapter(adapters, "reasoner").calls[-1]["thinking"] is not None


async def test_thinking_plus_structured_conflict_no_candidate(container):
    # 跨维度冲突：要思考又要结构化 → 推理模型缺结构化、普通模型缺思考 → 无候选
    needs = ModelNeeds(
        thinking=ThinkingMode.REQUIRED,
        capabilities=frozenset({Capability.STRUCTURED_OUTPUT}),
    )
    with pytest.raises(GatewayError) as ei:
        await container.gateway.chat(req("fast-chat", needs=needs))
    assert ei.value.code == ErrorCode.NO_COMPATIBLE_MODEL
    reasons = {item["candidate"]: item["reason"] for item in ei.value.details["rejections"]}
    assert "thinking_unsupported" in reasons["fast-chat"]


async def test_pinned_no_capability_routing(container):
    needs = ModelNeeds(thinking=ThinkingMode.REQUIRED)
    with pytest.raises(GatewayError) as ei:
        await container.gateway.chat(req("fast-chat", needs=needs, pinned=True))
    assert ei.value.code == ErrorCode.NO_COMPATIBLE_MODEL


async def test_capability_routing(container, adapters):
    needs = ModelNeeds(capabilities=frozenset({Capability.TOOL_CALLING}))
    result = await container.gateway.chat(req("fast-chat", needs=needs))
    assert result.resolved_model == "fast-chat"  # fast-chat 支持 tool_calling


async def test_modal_degraded_fallback(container, adapters):
    """模态降级：图像请求路由到视觉模型 → 视觉模型不可达 → 降级到文本模型并剥离图片。"""
    from app.core.errors import ErrorCode as EC

    vision = get_adapter(adapters, "vision")
    vision.set_behavior(error_sequence=[EC.PROVIDER_ERROR, EC.PROVIDER_ERROR, EC.PROVIDER_ERROR])
    message = GatewayMessage(role="user", content=[
        {"type": "image", "url": "http://x/y.png"}, {"type": "text", "text": "看图"},
    ])
    result = await container.gateway.chat(req("fast-chat", messages=[message]))
    assert result.degraded is True                      # 标记模态降级
    assert result.resolved_model == "fast-chat"          # 降级到文本模型
    assert result.fallback_from == "fake/vision"
    # 降级后 payload 已剥离图片：fast-chat 收到的消息不含 image part
    last_call = get_adapter(adapters, "fast-chat").calls[-1]
    content = last_call["messages"][-1]["content"]
    assert isinstance(content, str) or not any(p.get("type") == "image" for p in content)
    # Trace 记录 degraded
    calls = container.usage.query_trace("trace-gw")
    assert calls[-1]["degraded"] == 1


async def test_modal_degraded_no_target(container, adapters):
    """视觉模型不可达且没有可用的文本降级目标 → no_compatible_model。"""
    from app.core.errors import ErrorCode as EC

    vision = get_adapter(adapters, "vision")
    vision.set_behavior(error_sequence=[EC.PROVIDER_ERROR, EC.PROVIDER_ERROR, EC.PROVIDER_ERROR])
    # 移除文本模型的 Adapter → 降级目标无可用通道
    for name in ("fast-chat", "reasoner", "tiny"):
        container.factory._adapters.pop(("fake", name), None)
    message = GatewayMessage(role="user", content=[
        {"type": "image", "url": "http://x/y.png"}, {"type": "text", "text": "看图"},
    ])
    with pytest.raises(GatewayError) as ei:
        await container.gateway.chat(req("fast-chat", messages=[message]))
    assert ei.value.code == ErrorCode.NO_COMPATIBLE_MODEL
