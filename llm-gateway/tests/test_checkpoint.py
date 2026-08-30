"""流式 checkpoint（1.3 断线续传的内容级恢复）+ cached 定价 + 运维兼容（X-Request-ID / Retry-After / 错误形状）。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.domain.events import StreamEventType
from app.domain.messages import GatewayMessage
from app.domain.model_request import GatewayRequest
from app.domain.result import Usage
from app.main import create_app
from tests.conftest import get_adapter, make_backoff, make_settings

H = {"X-API-Key": "test-key"}


def req(trace_id: str = "trace-cp", logical_model: str = "fast-chat") -> GatewayRequest:
    return GatewayRequest(
        logical_model=logical_model,
        messages=[GatewayMessage(role="user", content="stream checkpoint")],
        stream=True,
        trace_id=trace_id,
    )


async def collect(gateway, request):
    return [ev async for ev in gateway.stream(request)]


def make_checkpoint_app(profiles, adapters):
    return create_app(
        settings=make_settings(stream_checkpoint_enabled=True, stream_checkpoint_flush_interval=0.001),
        profiles=profiles,
        adapter_overrides=adapters,
        backoff=make_backoff(),
    )


async def test_stream_checkpoint_saved_on_done(profiles, adapters):
    from app.api.deps import build_container

    container = build_container(
        settings=make_settings(stream_checkpoint_enabled=True, stream_checkpoint_flush_interval=0.001),
        profiles=profiles,
        adapter_overrides=adapters,
        backoff=make_backoff(),
    )
    get_adapter(adapters, "fast-chat").set_behavior(stream_parts=["你好", " world"])
    events = await collect(container.gateway, req())
    assert events[-1].type == StreamEventType.DONE
    cp = container.usage.get_checkpoint("trace-cp")
    assert cp is not None
    assert cp["status"] == "success"
    assert cp["content"] == "你好 world"
    assert cp["model"] == "fast-chat"


async def test_stream_checkpoint_saved_on_error(profiles, adapters):
    from app.api.deps import build_container

    container = build_container(
        settings=make_settings(stream_checkpoint_enabled=True, stream_checkpoint_flush_interval=0.001),
        profiles=profiles,
        adapter_overrides=adapters,
        backoff=make_backoff(),
    )
    get_adapter(adapters, "fast-chat").set_behavior(stream_parts=["x", "y"], error_after=1, error="provider_error")
    await collect(container.gateway, req())
    cp = container.usage.get_checkpoint("trace-cp")
    assert cp is not None
    assert cp["status"] == "error"
    assert cp["content"] == "x"


async def test_stream_checkpoint_disabled_by_default(profiles, adapters):
    from app.api.deps import build_container

    container = build_container(
        settings=make_settings(),  # checkpoint 默认关闭
        profiles=profiles,
        adapter_overrides=adapters,
        backoff=make_backoff(),
    )
    await collect(container.gateway, req())
    assert container.usage.get_checkpoint("trace-cp") is None


def test_checkpoint_endpoint(profiles, adapters):
    get_adapter(adapters, "fast-chat").set_behavior(stream_parts=["ab", "cd"])
    app = make_checkpoint_app(profiles, adapters)
    client = TestClient(app)
    with client.stream("POST", "/stream", json={
        "logical_model": "fast-chat",
        "messages": [{"role": "user", "content": "hi"}],
        "trace_id": "cp-api",
    }, headers=H) as res:
        list(res.iter_lines())
    r = client.get("/streams/cp-api/checkpoint", headers=H)
    assert r.status_code == 200
    body = r.json()
    assert body["content"] == "abcd"
    assert body["status"] == "success"
    r2 = client.get("/streams/unknown-id/checkpoint", headers=H)
    assert r2.status_code == 404


def test_cached_pricing_in_cost():
    usage = Usage(input_tokens=1_000_000, output_tokens=1_000_000, cached_tokens=1_000_000, reasoning_tokens=1_000_000)
    price = {"input": 0.27, "output": 1.10, "cached": 0.07, "reasoning": 1.10}
    cost = usage.cost(price)
    assert cost == pytest.approx(0.27 + 1.10 + 0.07 + 1.10)


def test_x_request_id_header(client):
    r = client.post("/chat", json={
        "logical_model": "fast-chat",
        "messages": [{"role": "user", "content": "hi"}],
        "trace_id": "rid-123",
    }, headers=H)
    assert r.status_code == 200
    assert r.headers.get("X-Request-ID") == "rid-123"


def test_rate_limit_retry_after_and_openai_error_shape(client):
    # 令牌耗尽 → 429 + Retry-After + OpenAI 错误形状（把回填基准时间也归零，避免时序波动）
    import time
    limiter = client.app.state.container.limiter
    limiter._tokens = 0.0
    limiter._last = time.monotonic() + 60  # 回填基准放在未来 → 无论耗时多久令牌都 <1，确定触发 429
    r = client.post("/chat", json={
        "logical_model": "fast-chat",
        "messages": [{"role": "user", "content": "hi"}],
    }, headers=H)
    assert r.status_code == 429
    assert r.headers.get("Retry-After") == "1"
    body = r.json()["error"]
    assert body["type"] == "rate_limit_error"
    assert body["code"] == "rate_limited"
    assert "message" in body and "param" in body


def test_error_shape_openai_compatible(client):
    r = client.post("/chat", json={
        "logical_model": "nope", "messages": [{"role": "user", "content": "hi"}],
    }, headers=H)
    body = r.json()["error"]
    assert body["type"] == "invalid_request_error"
    assert body["code"] == "unknown_model"


def test_invalid_body_shape_openai_compatible(client):
    """请求体不是 JSON 对象（如 JSON 被包成字符串）→ 422 + OpenAI 形状的 validation_error。"""
    r = client.post("/chat", content='"{\\"logical_model\\":\\"demo-chat\\"}"', headers={
        "X-API-Key": "test-key", "Content-Type": "application/json",
    })
    assert r.status_code == 422
    body = r.json()["error"]
    assert body["type"] == "invalid_request_error"
    assert body["code"] == "validation_error"
    assert "param" in body and "details" in body


def test_invalid_body_bytes_does_not_500(client):
    """Content-Type 不是 JSON（body 以 bytes 进 FastAPI）→ 422 而非 500（details 需 JSON-safe）。"""
    r = client.post("/chat", content='{"logical_model":"demo-chat","messages":[]}',
                    headers={"X-API-Key": "test-key"})  # 未带 application/json
    assert r.status_code == 422
    body = r.json()["error"]
    assert body["code"] == "validation_error"
    assert isinstance(body["details"], list)
