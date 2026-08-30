"""OpenAI Responses API 适配器（作业选型：DeepSeek v4 pro → Responses API）+ 按模型独立限流。"""
from __future__ import annotations

import httpx
import pytest

from app.core.errors import ErrorCode, GatewayError
from app.domain.capabilities import Capability
from app.domain.events import StreamEventType
from app.domain.messages import GatewayMessage
from app.domain.model_profile import ModelProfile
from app.domain.model_request import GatewayRequest
from app.services.adapters import OpenAIResponsesAdapter
from app.services.upstream import OpenAIResponsesClient
from tests.conftest import get_adapter


def make_profile() -> ModelProfile:
    return ModelProfile(
        logical_model="v4-pro", provider="responses", upstream_model="v4-pro",
        capabilities=frozenset({Capability.STREAMING, Capability.STRUCTURED_OUTPUT}),
        thinking=__import__("app.domain.model_profile", fromlist=["ThinkingConfig"]).ThinkingConfig(
            supported=True, controllable=True),
    )


def _client(handler) -> OpenAIResponsesClient:
    return OpenAIResponsesClient(
        base_url="https://api.openai.com/v1", api_key="k",
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            headers={"Authorization": "Bearer k"},
        ),
    )


def test_build_payload_instructions_and_input():
    ad = OpenAIResponsesAdapter(make_profile(), None)
    payload = ad._build_payload(
        [
            {"role": "system", "content": "你是助手"},
            {"role": "user", "content": [{"type": "image", "url": "http://x/y.png"}, {"type": "text", "text": "看图"}]},
        ],
        model="v4-pro", generation={"max_tokens": 50, "temperature": 0.2},
        json_schema={"type": "object"}, thinking={"enabled": True},
    )
    assert payload["model"] == "v4-pro"
    assert payload["instructions"] == "你是助手"
    assert payload["max_output_tokens"] == 50
    assert payload["reasoning"] == {"effort": "high"}
    assert payload["text"]["format"]["type"] == "json_schema"
    item = payload["input"][0]
    assert item["content"][0]["type"] == "input_image"
    assert item["content"][1]["type"] == "input_text"


async def test_chat_parses_responses_output():
    def handler(request):
        assert request.url.path == "/v1/responses"
        return httpx.Response(200, json={
            "id": "resp_1", "status": "completed",
            "output": [
                {"type": "reasoning", "summary": [{"type": "summary_text", "text": "思考中"}]},
                {"type": "message", "role": "assistant",
                 "content": [{"type": "output_text", "text": "答案是 2"}]},
            ],
            "usage": {"input_tokens": 10, "output_tokens": 5,
                      "input_tokens_details": {"cached_tokens": 3},
                      "output_tokens_details": {"reasoning_tokens": 2}},
        })

    ad = OpenAIResponsesAdapter(make_profile(), _client(handler))
    resp = await ad.chat([{"role": "user", "content": "1+1=?"}], model="v4-pro",
                         generation={}, json_schema=None, thinking=None)
    assert resp.content == "答案是 2"
    assert resp.reasoning == "思考中"
    assert resp.finish_reason == "stop"
    assert resp.usage.cached_tokens == 3
    assert resp.usage.reasoning_tokens == 2


async def test_chat_status_failed_raises():
    def handler(request):
        return httpx.Response(200, json={
            "id": "r", "status": "failed",
            "error": {"code": "server_error", "message": "boom"},
            "output": [], "usage": {},
        })

    ad = OpenAIResponsesAdapter(make_profile(), _client(handler))
    with pytest.raises(GatewayError) as ei:
        await ad.chat([{"role": "user", "content": "hi"}], model="v4-pro",
                      generation={}, json_schema=None, thinking=None)
    assert ei.value.code == ErrorCode.PROVIDER_ERROR


async def test_stream_parses_responses_events():
    sse = (
        'event: response.output_text.delta\ndata: {"type":"response.output_text.delta","delta":"Hel"}\n\n'
        'event: response.output_text.delta\ndata: {"type":"response.output_text.delta","delta":"lo"}\n\n'
        'event: response.reasoning_summary_text.delta\ndata: {"type":"response.reasoning_summary_text.delta","delta":"想"}\n\n'
        'event: response.completed\ndata: {"type":"response.completed","response":{"usage":{"input_tokens":3,"output_tokens":2,"output_tokens_details":{"reasoning_tokens":1}}}}\n\n'
        'event: response.completed\ndata: {"type":"response.completed"}\n\n'
    )

    def handler(request):
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse.encode("utf-8"))

    ad = OpenAIResponsesAdapter(make_profile(), _client(handler))
    events = [ev async for ev in ad.stream([{"role": "user", "content": "hi"}], model="v4-pro",
                                           generation={}, json_schema=None, thinking=None)]
    types = [e.type for e in events]
    assert types == [StreamEventType.DELTA, StreamEventType.DELTA, StreamEventType.REASONING_DELTA,
                     StreamEventType.USAGE, StreamEventType.DONE]
    assert events[4].type == StreamEventType.DONE


async def test_ping():
    def handler(request):
        return httpx.Response(200, json={"id": "r", "status": "completed", "output": [], "usage": {}})

    ad = OpenAIResponsesAdapter(make_profile(), _client(handler))
    assert await ad.ping() is True


async def test_model_rate_limiter_per_model(container, adapters):
    """按模型独立限流：某模型超限 429，不影响其他模型。"""
    from app.core.ratelimit import ModelRateLimiter

    container.gateway.model_rate_limiter = ModelRateLimiter(requests_per_minute=3, burst=2)
    for _ in range(2):
        r = await container.gateway.chat(GatewayRequest(
            logical_model="fast-chat", messages=[GatewayMessage(role="user", content="hi")], trace_id="rl-1"))
        assert r.resolved_model == "fast-chat"
    with pytest.raises(GatewayError) as ei:
        await container.gateway.chat(GatewayRequest(
            logical_model="fast-chat", messages=[GatewayMessage(role="user", content="hi")], trace_id="rl-2"))
    assert ei.value.code == ErrorCode.RATE_LIMITED
    # 其他模型不受影响
    r = await container.gateway.chat(GatewayRequest(
        logical_model="vision", messages=[GatewayMessage(role="user", content="hi")], trace_id="rl-3"))
    assert r.resolved_model == "vision"


async def test_model_rate_limiter_disabled_by_default(container):
    assert container.gateway.model_rate_limiter.requests_per_minute == 0.0
