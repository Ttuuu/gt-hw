"""请求需求声明（ModelNeeds）与统一平台请求（GatewayRequest）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from .capabilities import Capability
from .messages import GatewayMessage
from .modality import Modality


class ThinkingMode(str, Enum):
    AUTO = "auto"
    REQUIRED = "required"
    FORBIDDEN = "forbidden"
    PREFERRED = "preferred"


class FallbackPolicyEnum(str, Enum):
    AUTO = "auto"        # 允许按禁令表 fallback
    NONE = "none"        # 禁止 fallback（固定模型）
    SAME_TIER = "same_tier"  # 仅同约束集内 fallback（如 thinking 必须保持）


@dataclass(frozen=True)
class ModelNeeds:
    required_input_modalities: frozenset[Modality] = frozenset({Modality.TEXT})
    required_output_modality: Modality = Modality.TEXT
    capabilities: frozenset[Capability] = frozenset()
    thinking: ThinkingMode = ThinkingMode.AUTO
    thinking_budget: int | None = None
    max_output_tokens: int | None = None
    context_budget: int | None = None
    pinned: bool = False
    fallback_policy: FallbackPolicyEnum = FallbackPolicyEnum.AUTO
    reproducible: bool = False
    compliance_tags: frozenset[str] = frozenset()

    @classmethod
    def infer_from_messages(cls, messages: list[GatewayMessage]) -> "ModelNeeds":
        """从消息 content parts 推断输入模态需求（含 image/audio/video part）。"""
        mods: set[Modality] = {Modality.TEXT}
        for msg in messages:
            for part in msg.content_parts():
                if part.type == "image":
                    mods.add(Modality.IMAGE)
                elif part.type == "audio":
                    mods.add(Modality.AUDIO)
                elif part.type == "video":
                    mods.add(Modality.VIDEO)
        return cls(required_input_modalities=frozenset(mods))


@dataclass
class GatewayRequest:
    logical_model: str
    messages: list[GatewayMessage]
    prompt_ref: dict[str, Any] | None = None  # {name, version, variables}
    json_schema: dict[str, Any] | None = None
    stream: bool = False
    temperature: float | None = None
    max_tokens: int | None = None
    thinking: ThinkingMode = ThinkingMode.AUTO
    thinking_budget: int | None = None
    needs: ModelNeeds | None = None
    idempotency_key: str | None = None
    trace_id: str | None = None
    run_id: str | None = None
    step_id: str | None = None
    deadline_ms: float | None = None
    client_fingerprint: str | None = None  # 调用方应用标识（API Key 短指纹）
    pinned: bool = False
    fallback_policy: FallbackPolicyEnum = FallbackPolicyEnum.AUTO
    reproducible: bool = False
    compliance_tags: frozenset[str] = frozenset()

    def effective_needs(self) -> ModelNeeds:
        """请求级字段（thinking/max_tokens/pinned…）与 needs 声明合并，请求级优先。"""
        base = self.needs or ModelNeeds.infer_from_messages(self.messages)
        return ModelNeeds(
            required_input_modalities=base.required_input_modalities,
            required_output_modality=base.required_output_modality,
            capabilities=base.capabilities,
            thinking=self.thinking if self.thinking != ThinkingMode.AUTO else base.thinking,
            thinking_budget=self.thinking_budget if self.thinking_budget is not None else base.thinking_budget,
            max_output_tokens=self.max_tokens if self.max_tokens is not None else base.max_output_tokens,
            context_budget=base.context_budget,
            pinned=self.pinned or base.pinned,
            fallback_policy=self.fallback_policy if self.fallback_policy != FallbackPolicyEnum.AUTO else base.fallback_policy,
            reproducible=self.reproducible or base.reproducible,
            compliance_tags=base.compliance_tags,
        )
