"""Provider Adapter：SDK 对象不离开 Adapter，只返回 str+Usage（PPT5 06）；FakeAdapter 供测试/离线演示。
上游格式兼容（强制要求）：OpenAI Compatible 与 Anthropic Messages 两种上游格式都归一化到统一领域协议。"""
from __future__ import annotations

import asyncio
import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from ..core.errors import ErrorCode, GatewayError
from ..domain.events import StreamEvent, StreamEventType
from ..domain.model_profile import ModelProfile
from ..domain.result import FinishReason, Usage
from .upstream import AnthropicClient, OpenAICompatibleClient, OpenAIResponsesClient


@dataclass
class ProviderResponse:
    content: str
    usage: Usage
    finish_reason: str = FinishReason.STOP
    reasoning: str | None = None


class ProviderAdapter(ABC):
    profile: ModelProfile

    @abstractmethod
    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str,
        generation: dict[str, Any],
        json_schema: str | None,
        thinking: dict[str, Any] | None,
        request_id: str | None = None,
    ) -> ProviderResponse: ...

    @abstractmethod
    def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str,
        generation: dict[str, Any],
        json_schema: str | None,
        thinking: dict[str, Any] | None,
        request_id: str | None = None,
    ) -> AsyncIterator[StreamEvent]: ...

    @abstractmethod
    async def ping(self) -> bool:
        """主动健康探测：发一个最小短请求（max_tokens=1 级别），new-api 风格。"""


class OpenAICompatibleAdapter(ProviderAdapter):
    """OpenAI Compatible 上游适配器：领域消息 ↔ 供应商格式双向翻译。"""

    def __init__(self, profile: ModelProfile, client: OpenAICompatibleClient):
        self.profile = profile
        self.client = client

    @staticmethod
    def _translate_image_parts(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """领域图像 part（type:image / url|base64）→ OpenAI 格式（type:image_url）。"""
        out: list[dict[str, Any]] = []
        for m in messages:
            content = m.get("content")
            if not isinstance(content, list):
                out.append(m)
                continue
            parts: list[dict[str, Any]] = []
            for part in content:
                if part.get("type") == "image":
                    if part.get("url"):
                        parts.append({"type": "image_url", "image_url": {"url": part["url"]}})
                    elif part.get("base64"):
                        media = part.get("media_type", "image/png")
                        parts.append({"type": "image_url",
                                      "image_url": {"url": f"data:{media};base64,{part['base64']}"}})
                else:
                    parts.append(part)
            out.append({**m, "content": parts})
        return out

    def _build_payload(
        self, messages: list[dict[str, Any]], *, model: str, generation: dict[str, Any],
        json_schema: str | None, thinking: dict[str, Any] | None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"model": model, "messages": self._translate_image_parts(messages)}
        if "temperature" in generation:
            payload["temperature"] = generation["temperature"]
        if "max_tokens" in generation:
            payload["max_tokens"] = generation["max_tokens"]
        if json_schema and "structured_output" in str(self.profile.capabilities):
            payload["response_format"] = {"type": "json_schema", "json_schema": {"name": "output", "schema": {}}}
        if thinking:
            payload["thinking"] = thinking
        return payload

    async def chat(self, messages, *, model, generation, json_schema, thinking, request_id=None) -> ProviderResponse:
        payload = self._build_payload(messages, model=model, generation=generation, json_schema=json_schema, thinking=thinking)
        data = await self.client.chat_completion(payload, request_id=request_id)
        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        content = message.get("content") or ""
        reasoning = message.get("reasoning_content") or message.get("reasoning")
        usage_raw = data.get("usage") or {}
        usage = Usage(
            input_tokens=usage_raw.get("prompt_tokens", 0),
            output_tokens=usage_raw.get("completion_tokens", 0),
            cached_tokens=usage_raw.get("prompt_tokens_details", {}).get("cached_tokens", 0)
            if isinstance(usage_raw.get("prompt_tokens_details"), dict) else 0,
            reasoning_tokens=usage_raw.get("completion_tokens_details", {}).get("reasoning_tokens", 0)
            if isinstance(usage_raw.get("completion_tokens_details"), dict) else 0,
        )
        if choice.get("finish_reason") == "content_filter":
            raise GatewayError(ErrorCode.REFUSAL, "content filter triggered", http_status=403)
        return ProviderResponse(content=content, reasoning=reasoning, usage=usage, finish_reason=choice.get("finish_reason") or FinishReason.STOP)

    async def stream(self, messages, *, model, generation, json_schema, thinking, request_id=None) -> AsyncIterator[StreamEvent]:
        payload = self._build_payload(messages, model=model, generation=generation, json_schema=json_schema, thinking=thinking)
        async for chunk in self.client.stream_chat_completion(payload, request_id=request_id):
            if chunk.delta:
                yield StreamEvent.delta(chunk.delta)
            if chunk.reasoning:
                yield StreamEvent.reasoning_delta(chunk.reasoning)
            if chunk.finish_reason:
                if chunk.finish_reason == "content_filter":
                    yield StreamEvent.failed(ErrorCode.REFUSAL.value, "streaming")
                    return
                if chunk.finish_reason == "length":
                    yield StreamEvent.failed(ErrorCode.OUTPUT_TRUNCATED.value, "streaming")
                    return
            if chunk.usage:
                yield StreamEvent.usage(chunk.usage)
        yield StreamEvent.done()

    async def ping(self) -> bool:
        """最小短请求探测：max_tokens=1 的 chat completion。"""
        try:
            await self.client.chat_completion({
                "model": self.profile.upstream_model,
                "messages": [{"role": "user", "content": "ping"}],
                "max_tokens": 1,
            })
            return True
        except GatewayError:
            return False


class AnthropicAdapter(ProviderAdapter):
    """Anthropic Messages API 上游适配器（kind: anthropic）：领域消息 ↔ Anthropic 格式双向翻译。"""

    def __init__(self, profile: ModelProfile, client: AnthropicClient):
        self.profile = profile
        self.client = client

    def _build_payload(self, messages, *, model, generation, json_schema, thinking) -> dict[str, Any]:
        system_parts = [m["content"] for m in messages if m["role"] == "system" and isinstance(m["content"], str)]
        body = [m for m in messages if m["role"] != "system"]
        anthropic_messages: list[dict[str, Any]] = []
        for m in body:
            content = m["content"]
            if isinstance(content, str):
                anthropic_messages.append({"role": m["role"], "content": content})
            else:
                blocks: list[dict[str, Any]] = []
                for part in content:
                    t = part.get("type", "text")
                    if t == "text":
                        blocks.append({"type": "text", "text": part.get("text", "")})
                    elif t == "image":
                        src = part.get("source")
                        if src:
                            blocks.append({"type": "image", "source": src})
                        elif part.get("url"):
                            blocks.append({"type": "image", "source": {"type": "url", "url": part["url"]}})
                        elif part.get("base64"):
                            blocks.append({"type": "image", "source": {
                                "type": "base64", "media_type": part.get("media_type", "image/png"), "data": part["base64"]}})
                anthropic_messages.append({"role": m["role"], "content": blocks})
        payload: dict[str, Any] = {
            "model": model,
            "messages": anthropic_messages,
            "max_tokens": generation.get("max_tokens")
            or (self.profile.generation.max_tokens if self.profile.generation else None)
            or 1024,  # Anthropic 强制要求 max_tokens
        }
        if system_parts:
            payload["system"] = "\n".join(system_parts)
        if json_schema:
            payload["system"] = (payload.get("system", "") + f"\n输出必须符合如下 JSON Schema：{json.dumps(json_schema, ensure_ascii=False)}").strip()
        if "temperature" in generation:
            payload["temperature"] = generation["temperature"]
        if thinking is not None:
            payload["thinking"] = (
                {"type": "enabled", "budget_tokens": thinking.get("budget") or 2048}
                if thinking.get("enabled") else {"type": "disabled"}
            )
        return payload

    @staticmethod
    def _map_stop_reason(stop: str | None) -> str:
        return {
            "end_turn": FinishReason.STOP,
            "stop_sequence": FinishReason.STOP,
            "max_tokens": FinishReason.LENGTH,
            "tool_use": FinishReason.TOOL_CALLS,
            "pause_turn": FinishReason.STOP,
        }.get(stop or "", FinishReason.STOP)

    async def chat(self, messages, *, model, generation, json_schema, thinking, request_id=None) -> ProviderResponse:
        payload = self._build_payload(messages, model=model, generation=generation, json_schema=json_schema, thinking=thinking)
        data = await self.client.messages(payload, request_id=request_id)
        content = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        reasoning = "".join(b.get("thinking", "") for b in data.get("content", []) if b.get("type") == "thinking")
        usage_raw = data.get("usage") or {}
        usage = Usage(
            input_tokens=usage_raw.get("input_tokens", 0),
            output_tokens=usage_raw.get("output_tokens", 0),
            cached_tokens=usage_raw.get("cache_read_input_tokens", 0),
        )
        stop = data.get("stop_reason")
        if stop == "refusal":
            raise GatewayError(ErrorCode.REFUSAL, "content refused by upstream", http_status=403)
        return ProviderResponse(content=content, reasoning=reasoning or None, usage=usage,
                                finish_reason=self._map_stop_reason(stop))

    async def stream(self, messages, *, model, generation, json_schema, thinking, request_id=None) -> AsyncIterator[StreamEvent]:
        payload = self._build_payload(messages, model=model, generation=generation, json_schema=json_schema, thinking=thinking)
        usage: dict[str, Any] = {}
        async for chunk in self.client.stream_messages(payload, request_id=request_id):
            if chunk.reasoning:
                yield StreamEvent.reasoning_delta(chunk.reasoning)
            if chunk.delta:
                yield StreamEvent.delta(chunk.delta)
            if chunk.finish_reason:
                if chunk.finish_reason == "refusal":
                    yield StreamEvent.failed(ErrorCode.REFUSAL.value, "streaming")
                    return
                if chunk.finish_reason == "max_tokens":
                    yield StreamEvent.failed(ErrorCode.OUTPUT_TRUNCATED.value, "streaming")
                    return
            if chunk.usage:
                usage.update(chunk.usage)  # Anthropic 的 usage 分散在 message_start / message_delta，合并后统一在末尾发出
        if usage:
            yield StreamEvent.usage(usage)
        yield StreamEvent.done()

    async def ping(self) -> bool:
        try:
            await self.client.messages({
                "model": self.profile.upstream_model,
                "messages": [{"role": "user", "content": "ping"}],
                "max_tokens": 1,
            })
            return True
        except GatewayError:
            return False


class FakeAdapter(ProviderAdapter):
    """测试/离线演示用：行为可编程（成功 / 报错 / 截断 / 结构化失败 / 流式中断）。"""

    def __init__(self, profile: ModelProfile, behavior: dict[str, Any] | None = None):
        self.profile = profile
        self.behavior: dict[str, Any] = behavior or {}
        self.calls: list[dict[str, Any]] = []

    def set_behavior(self, **kwargs: Any) -> None:
        self.behavior.update(kwargs)

    def _usage(self) -> Usage:
        return Usage(
            input_tokens=self.behavior.get("input_tokens", 10),
            output_tokens=self.behavior.get("output_tokens", 20),
            reasoning_tokens=self.behavior.get("reasoning_tokens", 0),
        )

    async def chat(self, messages, *, model, generation, json_schema, thinking, request_id=None) -> ProviderResponse:
        self.calls.append({"model": model, "messages": messages, "json_schema": json_schema, "thinking": thinking})
        delay = self.behavior.get("delay")
        if delay:
            await asyncio.sleep(delay)
        errors = self.behavior.get("error_sequence")
        if errors is not None:
            err = errors[min(len(self.calls) - 1, len(errors) - 1)]
            if err:
                code = err if isinstance(err, ErrorCode) else ErrorCode(err)
                raise GatewayError(code, f"fake adapter error: {code.value}")
        error = self.behavior.get("error")
        if error:
            code = error if isinstance(error, ErrorCode) else ErrorCode(error)
            raise GatewayError(code, f"fake adapter error: {code.value}")
        seq = self.behavior.get("content_sequence")
        if seq is not None:
            content = seq[min(len(self.calls) - 1, len(seq) - 1)]
        else:
            content = self.behavior.get("content")
            if content is None:
                content = f"fake response from {model} (len={len(messages)})"
        trunc_seq = self.behavior.get("truncate_sequence")
        truncate_now = (
            self.behavior.get("truncate", False)
            if trunc_seq is None
            else trunc_seq[min(len(self.calls) - 1, len(trunc_seq) - 1)]
        )
        if truncate_now:
            return ProviderResponse(content=content, usage=self._usage(), finish_reason=FinishReason.LENGTH)
        if self.behavior.get("refusal"):
            raise GatewayError(ErrorCode.REFUSAL, "fake refusal", http_status=403)
        reasoning = self.behavior.get("reasoning")
        return ProviderResponse(content=content, usage=self._usage(), finish_reason=FinishReason.STOP, reasoning=reasoning)

    async def stream(self, messages, *, model, generation, json_schema, thinking, request_id=None) -> AsyncIterator[StreamEvent]:
        self.calls.append({"model": model, "messages": messages, "stream": True})
        delay = self.behavior.get("delay")
        if delay:
            await asyncio.sleep(delay)
        raw_error = self.behavior.get("raw_error")
        if raw_error:
            raise RuntimeError(raw_error)  # 模拟非 GatewayError 异常（上游解析类 bug）
        reasoning = self.behavior.get("reasoning")
        if reasoning:
            for piece in reasoning:
                yield StreamEvent.reasoning_delta(piece)
        if self.behavior.get("error_after") == 0:
            raise GatewayError(self.behavior.get("error", ErrorCode.PROVIDER_ERROR), "fake stream error at start")
        parts = self.behavior.get("stream_parts")
        if parts is None:
            parts = ["hello ", "from ", model]
        part_delay = self.behavior.get("part_delay")
        for i, part in enumerate(parts):
            if part_delay:
                await asyncio.sleep(part_delay)  # 慢速模型：chunk 间延迟，便于演示取消
            if self.behavior.get("error_after") is not None and i >= self.behavior["error_after"]:
                raise GatewayError(self.behavior.get("error", ErrorCode.PROVIDER_ERROR), "fake stream error mid")
            yield StreamEvent.delta(part)
        yield StreamEvent.usage({"input_tokens": 10, "output_tokens": sum(len(p) for p in parts), "total_tokens": 10 + sum(len(p) for p in parts)})
        yield StreamEvent.done()

    async def ping(self) -> bool:
        """探测是否健康（behavior["healthy"]，默认健康）。"""
        return bool(self.behavior.get("healthy", True))


class ProviderFactory:
    """按 (provider, upstream_model) 提供 Adapter（工厂模式）。"""

    def __init__(self):
        self._adapters: dict[tuple[str, str], ProviderAdapter] = {}
        self._profiles: dict[tuple[str, str], ModelProfile] = {}

    def register(self, profile: ModelProfile, adapter: ProviderAdapter) -> None:
        self._adapters[(profile.provider, profile.upstream_model)] = adapter
        self._profiles[(profile.provider, profile.upstream_model)] = profile

    def has(self, profile: ModelProfile) -> bool:
        return (profile.provider, profile.upstream_model) in self._adapters

    def has_channel(self, provider: str, upstream: str) -> bool:
        return (provider, upstream) in self._adapters

    def get(self, profile: ModelProfile) -> ProviderAdapter:
        return self.get_for(profile.provider, profile.upstream_model)

    def get_for(self, provider: str, upstream: str) -> ProviderAdapter:
        adapter = self._adapters.get((provider, upstream))
        if adapter is None:
            raise GatewayError(
                ErrorCode.PROVIDER_ERROR,
                f"no adapter registered for provider={provider} model={upstream}",
                http_status=502,
            )
        return adapter

    def all(self) -> list[tuple[ModelProfile, ProviderAdapter]]:
        """所有已注册 (profile, adapter)，供健康探测枚举。"""
        return [(self._profiles[k], a) for k, a in self._adapters.items()]

    def registered_models(self) -> list[str]:
        return [u for (_, u) in self._adapters]


class OpenAIResponsesAdapter(ProviderAdapter):
    """OpenAI Responses API 上游适配器（kind: responses；作业选型：DeepSeek v4 pro → Responses API）。
    领域消息 ↔ Responses 格式（instructions / input items / text.format / reasoning）双向翻译。"""

    def __init__(self, profile: ModelProfile, client: OpenAIResponsesClient):
        self.profile = profile
        self.client = client

    def _build_payload(self, messages, *, model, generation, json_schema, thinking) -> dict[str, Any]:
        instructions = "\n".join(m["content"] for m in messages
                                  if m["role"] == "system" and isinstance(m["content"], str))
        input_items: list[dict[str, Any]] = []
        for m in messages:
            if m["role"] == "system":
                continue
            content = m["content"]
            if isinstance(content, str):
                input_items.append({"role": m["role"], "content": [{"type": "input_text", "text": content}]})
            else:
                parts: list[dict[str, Any]] = []
                for part in content:
                    t = part.get("type", "text")
                    if t == "text":
                        parts.append({"type": "input_text", "text": part.get("text", "")})
                    elif t == "image":
                        if part.get("url"):
                            parts.append({"type": "input_image", "image_url": part["url"]})
                        elif part.get("base64"):
                            media = part.get("media_type", "image/png")
                            parts.append({"type": "input_image", "image_url": f"data:{media};base64,{part['base64']}"})
                input_items.append({"role": m["role"], "content": parts})
        payload: dict[str, Any] = {"model": model, "input": input_items}
        if instructions:
            payload["instructions"] = instructions
        if "temperature" in generation:
            payload["temperature"] = generation["temperature"]
        if "max_tokens" in generation:
            payload["max_output_tokens"] = generation["max_tokens"]
        if json_schema:
            payload["text"] = {"format": {"type": "json_schema", "name": "output", "schema": json_schema}}
        if thinking is not None:
            payload["reasoning"] = {"effort": "high" if thinking.get("enabled") else "low"}
        return payload

    async def chat(self, messages, *, model, generation, json_schema, thinking, request_id=None) -> ProviderResponse:
        payload = self._build_payload(messages, model=model, generation=generation, json_schema=json_schema, thinking=thinking)
        data = await self.client.responses(payload, request_id=request_id)
        if data.get("status") == "failed":
            err = data.get("error") or {}
            raise GatewayError(ErrorCode.PROVIDER_ERROR, f"responses failed: {err.get('message')}", http_status=502)
        content = "".join(
            part.get("text", "")
            for item in data.get("output", []) if item.get("type") == "message"
            for part in item.get("content", []) if part.get("type") == "output_text"
        )
        reasoning = "".join(
            (summ or {}).get("text", "")
            for item in data.get("output", []) if item.get("type") == "reasoning"
            for summ in item.get("summary", []) or []
        )
        usage_raw = data.get("usage") or {}
        usage = Usage(
            input_tokens=usage_raw.get("input_tokens", 0),
            output_tokens=usage_raw.get("output_tokens", 0),
            cached_tokens=(usage_raw.get("input_tokens_details") or {}).get("cached_tokens", 0),
            reasoning_tokens=(usage_raw.get("output_tokens_details") or {}).get("reasoning_tokens", 0),
        )
        return ProviderResponse(content=content, reasoning=reasoning or None, usage=usage, finish_reason=FinishReason.STOP)

    async def stream(self, messages, *, model, generation, json_schema, thinking, request_id=None) -> AsyncIterator[StreamEvent]:
        payload = self._build_payload(messages, model=model, generation=generation, json_schema=json_schema, thinking=thinking)
        usage: dict[str, Any] = {}
        async for chunk in self.client.stream_responses(payload, request_id=request_id):
            if chunk.reasoning:
                yield StreamEvent.reasoning_delta(chunk.reasoning)
            if chunk.delta:
                yield StreamEvent.delta(chunk.delta)
            if chunk.finish_reason:
                if chunk.finish_reason != "stop":
                    yield StreamEvent.failed(ErrorCode.PROVIDER_ERROR.value, "streaming")
                    return
            if chunk.usage:
                usage.update(chunk.usage)
        if usage:
            yield StreamEvent.usage(usage)
        yield StreamEvent.done()

    async def ping(self) -> bool:
        try:
            await self.client.responses({
                "model": self.profile.upstream_model,
                "input": [{"role": "user", "content": [{"type": "input_text", "text": "ping"}]}],
                "max_output_tokens": 1,
            })
            return True
        except GatewayError:
            return False
