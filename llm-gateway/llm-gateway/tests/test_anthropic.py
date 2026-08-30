"""Anthropic Messages 兼容：上游格式翻译（kind: anthropic）+ 对外 /v1/messages 端点（强制要求）。"""
from __future__ import annotations

import httpx
import pytest

from app.core.errors import ErrorCode, GatewayError
from app.domain.capabilities import Capability
from app.domain.events import StreamEventType
from app.domain.model_profile import ModelProfile
from app.services.adapters import AnthropicAdapter
from app.services.upstream import AnthropicClient

H = {"X-API-Key": "test-key"}


def make_profile() -> ModelProfile:
    return ModelProfile(
        logical_model="claude", provider="anthropic", upstream_model="claude-x",
        capabilities=frozenset({Capability.STREAMING, Capability.STRUCTURED_OUTPUT}),
    )


# ---------- 请求翻译（纯方法） ----------

def test_build_payload_system_blocks_thinking():
    ad = AnthropicAdapter(make_profile(), None)  # _build_payload 不需要 client
    payload = ad._build_payload(
        [
            {"role": "system", "content": "你是助手"},
            {"role": "user", "content": [{"type": "image", "url": "http://x/y.png"}, {"type": "text", "text": "看图"}]},
        ],
        model="claude-x",
        generation={"max_tokens": 50, "temperature": 0.2},
        json_schema={"type": "object"},
        thinking={"enabled": True, "budget": 1024},
    )
    assert payload["model"] == "claude-x"
    assert payload["max_tokens"] == 50
    assert payload["temperature"] == 0.2
    assert payload["thinking"] == {"type": "enabled", "budget_tokens": 1024}
    assert "你是助手" in payload["system"] and "JSON Schema" in payload["system"]
    user_msg = payload["messages"][0]
    assert user_msg["content"][0]["type"] == "image"
    assert user_msg["content"][0]["source"] == {"type": "url", "url": "http://x/y.png"}


def test_build_payload_max_tokens_required_default():
    ad = AnthropicAdapter(make_profile(), None)
    payload = ad._build_payload([{"role": "user", "content": "hi"}], model="claude-x",
                                generation={}, json_schema=None, thinking=None)
    assert payload["max_tokens"] == 1024  # Anthropic 强制要求
    assert "thinking" not in payload


def test_build_payload_thinking_disabled():
    ad = AnthropicAdapter(make_profile(), None)
    payload = ad._build_payload([{"role": "user", "content": "hi"}], model="claude-x",
                                generation={}, json_schema=None, thinking={"enabled": False})
    assert payload["thinking"] == {"type": "disabled"}


# ---------- 响应翻译（MockTransport 驱动，不依赖真实上游） ----------

def _client(handler) -> AnthropicClient:
    transport = httpx.MockTransport(handler)
    return AnthropicClient(
        base_url="https://api.anthropic.com", api_key="k",
        client=httpx.AsyncClient(
            transport=transport,
            headers={"x-api-key": "k", "anthropic-version": "2023-06-01", "content-type": "application/json"},
        ),
    )


async def test_chat_parses_anthropic_response():
    def handler(request):
        assert request.url.path == "/v1/messages"
        assert request.headers["x-api-key"] == "k"
        return httpx.Response(200, json={
            "id": "msg_1", "type": "message", "role": "assistant",
            "content": [{"type": "text", "text": "hello"}, {"type": "thinking", "thinking": "思考中"}],
            "model": "claude-x", "stop_reason": "end_turn",
            "usage": {"input_tokens": 10, "output_tokens": 20, "cache_read_input_tokens": 5},
        })

    ad = AnthropicAdapter(make_profile(), _client(handler))
    resp = await ad.chat([{"role": "user", "content": "hi"}], model="claude-x",
                         generation={}, json_schema=None, thinking=None)
    assert resp.content == "hello"
    assert resp.reasoning == "思考中"
    assert resp.finish_reason == "stop"
    assert resp.usage.input_tokens == 10
    assert resp.usage.cached_tokens == 5


async def test_chat_stop_reason_length():
    def handler(request):
        return httpx.Response(200, json={
            "id": "m", "type": "message", "role": "assistant",
            "content": [{"type": "text", "text": "截断"}], "model": "claude-x",
            "stop_reason": "max_tokens", "usage": {"input_tokens": 1, "output_tokens": 2},
        })

    ad = AnthropicAdapter(make_profile(), _client(handler))
    resp = await ad.chat([{"role": "user", "content": "hi"}], model="claude-x",
                         generation={}, json_schema=None, thinking=None)
    assert resp.finish_reason == "length"


async def test_chat_refusal_raises():
    def handler(request):
        return httpx.Response(200, json={
            "id": "m", "type": "message", "role": "assistant",
            "content": [], "model": "claude-x", "stop_reason": "refusal", "usage": {},
        })

    ad = AnthropicAdapter(make_profile(), _client(handler))
    with pytest.raises(GatewayError) as ei:
        await ad.chat([{"role": "user", "content": "hi"}], model="claude-x",
                      generation={}, json_schema=None, thinking=None)
    assert ei.value.code == ErrorCode.REFUSAL


async def test_stream_parses_anthropic_events():
    sse = (
        'event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":10}}}\n\n'
        'event: content_block_delta\ndata: {"type":"content_block_delta","delta":{"type":"thinking_delta","thinking":"想"}}\n\n'
        'event: content_block_delta\ndata: {"type":"content_block_delta","delta":{"type":"text_delta","text":"hi"}}\n\n'
        'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":2}}\n\n'
        'event: message_stop\ndata: {"type":"message_stop"}\n\n'
    )

    def handler(request):
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse.encode("utf-8"))

    ad = AnthropicAdapter(make_profile(), _client(handler))
    events = [ev async for ev in ad.stream([{"role": "user", "content": "hi"}], model="claude-x",
                                            generation={}, json_schema=None, thinking=None)]
    types = [e.type for e in events]
    assert types == [StreamEventType.REASONING_DELTA, StreamEventType.DELTA, StreamEventType.USAGE, StreamEventType.DONE]
    assert events[0].data["delta"] == "想"
    assert events[1].data["delta"] == "hi"


async def test_ping():
    def handler_ok(request):
        return httpx.Response(200, json={"id": "m", "type": "message", "role": "assistant",
                                         "content": [{"type": "text", "text": ""}], "model": "claude-x",
                                         "stop_reason": "end_turn", "usage": {}})

    ad = AnthropicAdapter(make_profile(), _client(handler_ok))
    assert await ad.ping() is True

    def handler_fail(request):
        return httpx.Response(500, text="boom")

    ad2 = AnthropicAdapter(make_profile(), _client(handler_fail))
    assert await ad2.ping() is False
