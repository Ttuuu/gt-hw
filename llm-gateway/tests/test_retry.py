"""重试/fallback 编排：有界重试 + 指数退避 + 降级；黑名单错误不重试（1.2 章 19-20 / 1.3 章 35）。"""
from __future__ import annotations

import pytest

from app.core.errors import ErrorCode, GatewayError
from app.domain.messages import GatewayMessage
from app.domain.model_request import GatewayRequest
from tests.conftest import get_adapter


def req(logical_model: str = "fast-chat", **kw) -> GatewayRequest:
    return GatewayRequest(
        logical_model=logical_model,
        messages=[GatewayMessage(role="user", content="hi")],
        trace_id="trace-retry",
        **kw,
    )


async def test_retry_then_success(container, adapters):
    ad = get_adapter(adapters, "fast-chat")
    ad.set_behavior(error_sequence=[ErrorCode.PROVIDER_ERROR, None])
    result = await container.gateway.chat(req())
    assert result.attempts == 2
    assert result.retries == 1
    assert len(ad.calls) == 2


async def test_backoff_delays_recorded(container, adapters):
    delays: list[float] = []

    async def fake_sleep(d: float) -> None:
        delays.append(d)

    container.gateway.backoff.sleep = fake_sleep  # type: ignore[assignment]
    ad = get_adapter(adapters, "fast-chat")
    ad.set_behavior(error_sequence=[ErrorCode.PROVIDER_ERROR, ErrorCode.PROVIDER_ERROR, None])
    result = await container.gateway.chat(req())
    assert result.attempts == 3
    assert result.retries == 2
    assert len(delays) == 2
    assert all(d > 0 for d in delays)
    # 指数退避：第二次等待 >= 第一次
    assert delays[1] >= delays[0]


async def test_retry_exhausted_then_fallback(container, adapters):
    fast = get_adapter(adapters, "fast-chat")
    fast.set_behavior(error_sequence=[ErrorCode.PROVIDER_ERROR, ErrorCode.PROVIDER_ERROR, ErrorCode.PROVIDER_ERROR])
    result = await container.gateway.chat(req())
    assert result.fallback_from == "fake/fast-chat"  # 通道级 fallback 标记
    assert result.resolved_model != "fast-chat"
    assert result.provider == "fake"
    assert result.retries == 2  # max_attempts=3 → 3 次调用 = 2 次重试后 fallback


async def test_no_retry_on_auth_error(container, adapters):
    ad = get_adapter(adapters, "fast-chat")
    ad.set_behavior(error_sequence=[ErrorCode.AUTH_ERROR, None])
    with pytest.raises(GatewayError) as ei:
        await container.gateway.chat(req())
    assert ei.value.code == ErrorCode.AUTH_ERROR
    assert len(ad.calls) == 1  # 不重试


async def test_no_retry_on_validation_error(container, adapters):
    ad = get_adapter(adapters, "fast-chat")
    ad.set_behavior(error_sequence=[ErrorCode.INVALID_REQUEST, None])
    with pytest.raises(GatewayError) as ei:
        await container.gateway.chat(req())
    assert ei.value.code == ErrorCode.INVALID_REQUEST
    assert len(ad.calls) == 1


async def test_pinned_no_fallback(container, adapters):
    fast = get_adapter(adapters, "fast-chat")
    fast.set_behavior(error_sequence=[ErrorCode.PROVIDER_ERROR, ErrorCode.PROVIDER_ERROR, ErrorCode.PROVIDER_ERROR])
    with pytest.raises(GatewayError) as ei:
        await container.gateway.chat(req(pinned=True))
    assert ei.value.code == ErrorCode.PROVIDER_ERROR
    assert len(fast.calls) == 3  # 只重试不 fallback


async def test_fallback_count_bounded(container, adapters):
    # fast-chat 和 vision 都持续失败 → 只 fallback 一次（fallback_max=1）后报错
    for name in ("fast-chat", "vision"):
        get_adapter(adapters, name).set_behavior(
            error_sequence=[ErrorCode.PROVIDER_ERROR, ErrorCode.PROVIDER_ERROR, ErrorCode.PROVIDER_ERROR]
        )
    with pytest.raises(GatewayError) as ei:
        await container.gateway.chat(req())
    assert ei.value.code == ErrorCode.PROVIDER_ERROR
