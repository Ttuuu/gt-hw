"""Structured Output：三层校验 + 全有或全无 + 有界修复反馈（1.5 章 04-09）。"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

import jsonschema

from ..core.errors import ErrorCode, GatewayError
from ..domain.capabilities import Capability
from ..domain.model_profile import ModelProfile


@dataclass
class ValidationResult:
    ok: bool
    errors: list[str] = field(default_factory=list)


_CODE_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


class StructuredOutputService:
    def attach_schema(self, profile: ModelProfile, output_schema: dict[str, Any] | None) -> str | None:
        """按模型能力选择 json_schema / json_object（PPT5 04）。"""
        if not output_schema:
            return None
        if Capability.STRUCTURED_OUTPUT in profile.capabilities:
            return "json_schema"
        return "json_object"

    def extract(self, text: str) -> dict[str, Any]:
        cleaned = _CODE_FENCE.sub("", text.strip())
        try:
            data = json.loads(cleaned)
        except json.JSONDecodeError as e:
            raise GatewayError(
                ErrorCode.SCHEMA_VALIDATION_FAILED,
                f"output is not valid JSON: {e.msg} at line {e.lineno}",
                http_status=422,
            ) from e
        if not isinstance(data, dict):
            raise GatewayError(
                ErrorCode.SCHEMA_VALIDATION_FAILED,
                "output JSON must be an object",
                http_status=422,
            )
        return data

    def validate(self, data: dict[str, Any], schema: dict[str, Any]) -> ValidationResult:
        """字段结构 + 业务组合（additionalProperties/required 等）；全有或全无。"""
        try:
            jsonschema.validate(data, schema)
            return ValidationResult(ok=True)
        except jsonschema.ValidationError as e:
            path = ".".join(str(p) for p in e.path) or "(root)"
            return ValidationResult(ok=False, errors=[f"{path}: {e.message}"])

    def error_feedback(self, errors: list[str], max_items: int = 5) -> str:
        """Repair Loop 反喂协议：哪里错了 / 为什么错 / 允许修改什么（1.5 章 08）。"""
        items = "\n".join(f"- {e}" for e in errors[:max_items])
        return (
            "你的上一条输出未通过校验，请修正后仅输出符合 Schema 的 JSON（不要解释，不要调用工具）。\n"
            f"校验错误：\n{items}"
        )
