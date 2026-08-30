"""对外 API Pydantic 模型：平台自有协议（/chat /stream /runs）。"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class ChatMessage(BaseModel):
    role: str
    content: str | list[dict[str, Any]] | None = None
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None


class PromptRef(BaseModel):
    name: str
    version: str | None = None
    variables: dict[str, Any] = Field(default_factory=dict)


class NeedsDeclaration(BaseModel):
    thinking: Literal["auto", "required", "forbidden", "preferred"] = "auto"
    thinking_budget: int | None = None
    max_output_tokens: int | None = None
    context_budget: int | None = None
    pinned: bool = False
    fallback_policy: Literal["auto", "none", "same_tier"] = "auto"
    reproducible: bool = False


class GatewayChatRequest(BaseModel):
    logical_model: str
    messages: list[ChatMessage]
    prompt_ref: PromptRef | None = None
    json_schema: dict[str, Any] | None = None
    stream: bool = False
    temperature: float | None = None
    max_tokens: int | None = None
    thinking: Literal["auto", "required", "forbidden", "preferred"] = "auto"
    thinking_budget: int | None = None
    pinned: bool = False
    fallback_policy: Literal["auto", "none", "same_tier"] = "auto"
    reproducible: bool = False
    idempotency_key: str | None = None
    trace_id: str | None = None
    run_id: str | None = None
    step_id: str | None = None
    deadline_ms: float | None = None


class RunCreateRequest(BaseModel):
    logical_model: str
    messages: list[ChatMessage]
    prompt_ref: PromptRef | None = None
    json_schema: dict[str, Any] | None = None
    needs: NeedsDeclaration | None = None
    idempotency_key: str | None = None
    trace_id: str | None = None


# ---------- Prompt 持久化管理（参考 1-7：版本 + activate） ----------

class PromptCreateRequest(BaseModel):
    name: str
    version: str | None = None          # 缺省自动递增整数版本
    system_template: str
    input_schema: dict[str, Any] | None = None
    output_schema: dict[str, Any] | None = None
    few_shot: list[dict[str, Any]] = Field(default_factory=list)
    tool_defs: list[dict[str, Any]] | None = None
    generation: dict[str, Any] | None = None
    context_budget: int | None = None
    changelog: str = ""
    status: str = "active"
    activate: bool = True


class PromptRenderRequest(BaseModel):
    variables: dict[str, Any] = Field(default_factory=dict)
    version: str | None = None
