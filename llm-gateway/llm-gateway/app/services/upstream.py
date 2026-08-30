"""OpenAI Compatible 上游客户端：max_retries=0（关闭 SDK 隐式重试，重试权归 Gateway）。"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

import httpx

from ..core.errors import ErrorCode, GatewayError


@dataclass
class ProviderChunk:
    delta: str | None = None
    reasoning: str | None = None
    finish_reason: str | None = None
    usage: dict[str, Any] | None = None


class OpenAICompatibleClient:
    """轻量 OpenAI Compatible 客户端。不重试：任何重试/fallback 由 Gateway 编排。"""

    def __init__(self, base_url: str, api_key: str, timeout: float = 60.0, client: httpx.AsyncClient | None = None):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=timeout,
            headers={"Authorization": f"Bearer {api_key}"},
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    def _headers(self, request_id: str | None = None) -> dict[str, str]:
        if request_id:
            return {"X-Request-ID": request_id}
        return {}

    async def chat_completion(self, payload: dict[str, Any], request_id: str | None = None) -> dict[str, Any]:
        try:
            r = await self._client.post(f"{self.base_url}/chat/completions", json=payload,
                                        headers=self._headers(request_id))
        except httpx.HTTPError as e:
            raise GatewayError(ErrorCode.PROVIDER_ERROR, f"upstream connection error: {e}") from e
        return self._handle(r)

    async def stream_chat_completion(self, payload: dict[str, Any], request_id: str | None = None) -> AsyncIterator[ProviderChunk]:
        payload = {**payload, "stream": True, "stream_options": {"include_usage": True}}
        try:
            async with self._client.stream("POST", f"{self.base_url}/chat/completions", json=payload,
                                           headers=self._headers(request_id)) as r:
                if r.status_code >= 400:
                    body = (await r.aread()).decode("utf-8", "replace")[:500]
                    raise GatewayError(ErrorCode.PROVIDER_ERROR, f"upstream error {r.status_code}: {body}", http_status=502)
                buffer = ""
                async for line in r.aiter_lines():
                    buffer += line
                    if line == "":
                        for event in self._parse_sse(buffer):
                            yield event
                        buffer = ""
        except httpx.HTTPError as e:
            raise GatewayError(ErrorCode.PROVIDER_ERROR, f"upstream stream error: {e}") from e

    def _handle(self, r: httpx.Response) -> dict[str, Any]:
        if r.status_code == 429:
            raise GatewayError(ErrorCode.RATE_LIMITED, "upstream rate limited", http_status=429)
        if r.status_code >= 500:
            raise GatewayError(ErrorCode.PROVIDER_ERROR, f"upstream error {r.status_code}", http_status=502)
        if r.status_code >= 400:
            raise GatewayError(ErrorCode.PROVIDER_ERROR, f"upstream error {r.status_code}: {r.text[:300]}", http_status=502)
        return r.json()

    def _parse_sse(self, text: str) -> list[ProviderChunk]:
        events: list[ProviderChunk] = []
        for raw in text.split("\n\n"):
            data = None
            for line in raw.splitlines():
                if line.startswith("data:"):
                    data = line[5:].strip()
            if data is None or data == "[DONE]":
                continue
            try:
                obj = json.loads(data)
            except json.JSONDecodeError:
                continue
            choice = (obj.get("choices") or [{}])[0]
            delta = choice.get("delta") or {}
            events.append(ProviderChunk(
                delta=delta.get("content"),
                reasoning=delta.get("reasoning_content") or delta.get("reasoning"),
                finish_reason=choice.get("finish_reason"),
                usage=obj.get("usage"),
            ))
        return events


class AnthropicClient:
    """Anthropic Messages API 客户端（上游兼容 Anthropic 格式，强制要求）。
    不重试：任何重试/fallback 由 Gateway 编排。"""

    def __init__(
        self,
        base_url: str = "https://api.anthropic.com",
        api_key: str = "",
        anthropic_version: str = "2023-06-01",
        timeout: float = 60.0,
        client: httpx.AsyncClient | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=timeout,
            headers={
                "x-api-key": api_key,
                "anthropic-version": anthropic_version,
                "content-type": "application/json",
            },
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    def _headers(self, request_id: str | None = None) -> dict[str, str]:
        h = {"content-type": "application/json"}
        if request_id:
            h["X-Request-ID"] = request_id
        return h

    async def messages(self, payload: dict[str, Any], request_id: str | None = None) -> dict[str, Any]:
        try:
            r = await self._client.post(f"{self.base_url}/v1/messages", json=payload,
                                        headers=self._headers(request_id))
        except httpx.HTTPError as e:
            raise GatewayError(ErrorCode.PROVIDER_ERROR, f"anthropic connection error: {e}") from e
        if r.status_code == 429:
            raise GatewayError(ErrorCode.RATE_LIMITED, "anthropic rate limited", http_status=429)
        if r.status_code >= 500:
            raise GatewayError(ErrorCode.PROVIDER_ERROR, f"anthropic error {r.status_code}", http_status=502)
        if r.status_code >= 400:
            raise GatewayError(ErrorCode.PROVIDER_ERROR, f"anthropic error {r.status_code}: {r.text[:300]}", http_status=502)
        return r.json()

    async def stream_messages(self, payload: dict[str, Any], request_id: str | None = None) -> AsyncIterator[ProviderChunk]:
        payload = {**payload, "stream": True}
        try:
            async with self._client.stream("POST", f"{self.base_url}/v1/messages", json=payload,
                                           headers=self._headers(request_id)) as r:
                if r.status_code >= 400:
                    body = (await r.aread()).decode("utf-8", "replace")[:500]
                    raise GatewayError(ErrorCode.PROVIDER_ERROR, f"anthropic error {r.status_code}: {body}", http_status=502)
                buffer = ""
                async for line in r.aiter_lines():
                    buffer += line + "\n"
                    if line == "":
                        for ev in self._parse_events(buffer):
                            yield ev
                        buffer = ""
        except httpx.HTTPError as e:
            raise GatewayError(ErrorCode.PROVIDER_ERROR, f"anthropic stream error: {e}") from e

    def _parse_events(self, text: str) -> list[ProviderChunk]:
        chunks: list[ProviderChunk] = []
        for raw in text.split("\n\n"):
            event_type: str | None = None
            data: str | None = None
            for line in raw.splitlines():
                if line.startswith("event:"):
                    event_type = line[6:].strip()
                elif line.startswith("data:"):
                    data = line[5:].strip()
            if not data:
                continue
            try:
                obj = json.loads(data)
            except json.JSONDecodeError:
                continue
            t = obj.get("type") or event_type
            if t == "message_start":
                usage = (obj.get("message") or {}).get("usage") or {}
                chunks.append(ProviderChunk(usage={"input_tokens": usage.get("input_tokens", 0), "output_tokens": 0}))
            elif t == "content_block_delta":
                delta = obj.get("delta") or {}
                dt = delta.get("type")
                if dt == "text_delta":
                    chunks.append(ProviderChunk(delta=delta.get("text")))
                elif dt == "thinking_delta":
                    chunks.append(ProviderChunk(reasoning=delta.get("thinking")))
            elif t == "message_delta":
                delta = obj.get("delta") or {}
                usage = obj.get("usage") or {}
                chunks.append(ProviderChunk(
                    finish_reason=delta.get("stop_reason"),
                    usage={"output_tokens": usage.get("output_tokens", 0)} if usage else None,
                ))
            elif t == "error":
                err = obj.get("error") or {}
                raise GatewayError(ErrorCode.PROVIDER_ERROR, f"anthropic error: {err.get('message')}", http_status=502)
        return chunks


class OpenAIResponsesClient:
    """OpenAI Responses API 客户端（作业选型：DeepSeek v4 pro → Responses API）。
    不重试：重试/fallback 由 Gateway 编排。"""

    def __init__(self, base_url: str, api_key: str, timeout: float = 60.0, client: httpx.AsyncClient | None = None):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=timeout,
            headers={"Authorization": f"Bearer {api_key}"},
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    def _headers(self, request_id: str | None = None) -> dict[str, str]:
        return {"X-Request-ID": request_id} if request_id else {}

    async def responses(self, payload: dict[str, Any], request_id: str | None = None) -> dict[str, Any]:
        try:
            r = await self._client.post(f"{self.base_url}/responses", json=payload, headers=self._headers(request_id))
        except httpx.HTTPError as e:
            raise GatewayError(ErrorCode.PROVIDER_ERROR, f"responses connection error: {e}") from e
        if r.status_code == 429:
            raise GatewayError(ErrorCode.RATE_LIMITED, "responses rate limited", http_status=429)
        if r.status_code >= 500:
            raise GatewayError(ErrorCode.PROVIDER_ERROR, f"responses error {r.status_code}", http_status=502)
        if r.status_code >= 400:
            raise GatewayError(ErrorCode.PROVIDER_ERROR, f"responses error {r.status_code}: {r.text[:300]}", http_status=502)
        return r.json()

    async def stream_responses(self, payload: dict[str, Any], request_id: str | None = None) -> AsyncIterator[ProviderChunk]:
        payload = {**payload, "stream": True}
        try:
            async with self._client.stream("POST", f"{self.base_url}/responses", json=payload,
                                           headers=self._headers(request_id)) as r:
                if r.status_code >= 400:
                    body = (await r.aread()).decode("utf-8", "replace")[:500]
                    raise GatewayError(ErrorCode.PROVIDER_ERROR, f"responses error {r.status_code}: {body}", http_status=502)
                buffer = ""
                async for line in r.aiter_lines():
                    buffer += line + "\n"
                    if line == "":
                        for ev in self._parse_events(buffer):
                            yield ev
                        buffer = ""
        except httpx.HTTPError as e:
            raise GatewayError(ErrorCode.PROVIDER_ERROR, f"responses stream error: {e}") from e

    def _parse_events(self, text: str) -> list[ProviderChunk]:
        chunks: list[ProviderChunk] = []
        for raw in text.split("\n\n"):
            event_type: str | None = None
            data: str | None = None
            for line in raw.splitlines():
                if line.startswith("event:"):
                    event_type = line[6:].strip()
                elif line.startswith("data:"):
                    data = line[5:].strip()
            if not data:
                continue
            try:
                obj = json.loads(data)
            except json.JSONDecodeError:
                continue
            t = obj.get("type") or event_type
            if t == "response.output_text.delta":
                chunks.append(ProviderChunk(delta=obj.get("delta")))
            elif t == "response.reasoning_summary_text.delta":
                chunks.append(ProviderChunk(reasoning=obj.get("delta")))
            elif t == "response.completed":
                resp = obj.get("response") or {}
                usage = resp.get("usage") or {}
                chunks.append(ProviderChunk(finish_reason="stop", usage={
                    "input_tokens": usage.get("input_tokens", 0),
                    "output_tokens": usage.get("output_tokens", 0),
                    "cached_tokens": (usage.get("input_tokens_details") or {}).get("cached_tokens", 0),
                    "reasoning_tokens": (usage.get("output_tokens_details") or {}).get("reasoning_tokens", 0),
                }))
            elif t == "response.failed":
                err = (obj.get("response") or {}).get("error") or {}
                raise GatewayError(ErrorCode.PROVIDER_ERROR, f"responses failed: {err.get('message')}", http_status=502)
            elif t == "error":
                err = obj.get("error") or {}
                raise GatewayError(ErrorCode.PROVIDER_ERROR, f"responses error: {err.get('message')}", http_status=502)
        return chunks
