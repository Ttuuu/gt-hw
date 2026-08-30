"""流式：逐块转发 / 思考阶段 / 单一终态 / 首内容后不换模型（验收 7/8 + 不变量 2）。"""
from __future__ import annotations

from app.core.errors import ErrorCode
from app.domain.events import StreamEventType
from app.domain.messages import GatewayMessage
from app.domain.model_request import GatewayRequest, ThinkingMode
from tests.conftest import get_adapter


def req(logical_model: str = "fast-chat", **kw) -> GatewayRequest:
    return GatewayRequest(
        logical_model=logical_model,
        messages=[GatewayMessage(role="user", content="stream me")],
        stream=True,
        trace_id="trace-stream",
        **kw,
    )


async def collect(gateway, request):
    return [ev async for ev in gateway.stream(request)]


async def test_stream_delta_usage_done_terminal(container, adapters):
    get_adapter(adapters, "fast-chat").set_behavior(stream_parts=["a", "b", "c"])
    events = await collect(container.gateway, req())
    types = [e.type for e in events]
    assert types == [StreamEventType.DELTA, StreamEventType.DELTA, StreamEventType.DELTA,
                     StreamEventType.USAGE, StreamEventType.DONE]
    assert [e.data["delta"] for e in events[:3]] == ["a", "b", "c"]
    # 单一终态：没有 failed
    assert StreamEventType.FAILED not in types


async def test_reasoning_delta_before_content(container, adapters):
    get_adapter(adapters, "reasoner").set_behavior(
        reasoning=["思考中..."], stream_parts=["答案"]
    )
    events = await collect(container.gateway, req("reasoner", thinking=ThinkingMode.REQUIRED))
    assert events[0].type == StreamEventType.REASONING_DELTA
    assert events[1].type == StreamEventType.DELTA


async def test_fail_after_first_delta_no_fallback_no_retry(container, adapters):
    fast = get_adapter(adapters, "fast-chat")
    fast.set_behavior(stream_parts=["x", "y"], error_after=1, error=ErrorCode.PROVIDER_ERROR)
    events = await collect(container.gateway, req())
    types = [e.type for e in events]
    assert types == [StreamEventType.DELTA, StreamEventType.FAILED]
    assert events[1].data["code"] == ErrorCode.PROVIDER_ERROR.value
    assert len(fast.calls) == 1  # 不重试、不 fallback


async def test_fail_before_first_delta_retries_then_succeeds(container, adapters):
    fast = get_adapter(adapters, "fast-chat")
    fast.set_behavior(stream_parts=["ok", " done"], error_after=0, error=ErrorCode.PROVIDER_ERROR)
    # 首次流在首个事件前就失败 → 重试同一模型（无已见内容）
    events = await collect(container.gateway, req())
    assert events[-1].type == StreamEventType.DONE
    assert len(fast.calls) >= 2


async def test_fail_before_first_delta_falls_back(container, adapters):
    fast = get_adapter(adapters, "fast-chat")
    # 持续在首事件前失败（重试 3 次都失败）→ fallback 到 vision（默认正常流）
    fast.set_behavior(stream_parts=["x"], error_after=0, error=ErrorCode.PROVIDER_ERROR)
    events = await collect(container.gateway, req())
    assert events[-1].type == StreamEventType.DONE
    # fallback 后没有 fallback_from 信息在事件里，但 usage 记录里应有
    trace = container.usage.query_trace("trace-stream")
    assert trace[-1]["fallback_from"] == "fake/fast-chat"


async def test_raw_exception_yields_failed_terminal(container, adapters):
    """非 GatewayError 异常（上游解析类 bug）→ 归一化为 provider_error：重试+fallback 耗尽后 failed 终态，不裸 500。"""
    for ad in adapters.values():
        ad.set_behavior(raw_error="upstream parse bug")
    events = await collect(container.gateway, req())
    assert events[-1].type == StreamEventType.FAILED
    assert events[-1].data["code"] == ErrorCode.PROVIDER_ERROR.value
    assert StreamEventType.DONE not in [e.type for e in events]
    trace = container.usage.query_trace("trace-stream")
    assert trace[-1]["status"] == "failed"
    assert trace[-1]["error_code"] == "provider_error"
