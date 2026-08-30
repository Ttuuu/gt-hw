"""Structured Output：三层校验 + 全有或全无 + 修复反馈（1.5 章 04-09）。"""
from __future__ import annotations

import pytest

from app.core.errors import ErrorCode, GatewayError
from app.domain.capabilities import Capability
from app.domain.model_profile import ModelProfile
from app.services.structured import StructuredOutputService

SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["search_docs", "finish"]},
        "query": {"type": ["string", "null"]},
        "answer": {"type": ["string", "null"]},
    },
    "required": ["action", "query", "answer"],
    "additionalProperties": False,
}

svc = StructuredOutputService()


def test_extract_code_fence():
    data = svc.extract('```json\n{"action": "finish", "query": null, "answer": "done"}\n```')
    assert data["action"] == "finish"


def test_extract_syntax_error_raises_stable_code():
    with pytest.raises(GatewayError) as ei:
        svc.extract('{"action": "finish", ')
    assert ei.value.code == ErrorCode.SCHEMA_VALIDATION_FAILED


def test_layer2_structure_enum_error():
    data = {"action": "bogus", "query": "q", "answer": "a"}
    vr = svc.validate(data, SCHEMA)
    assert not vr.ok
    assert any("enum" in e or "action" in e for e in vr.errors)


def test_layer3_business_required_error():
    data = {"action": "finish", "query": None}  # 缺 answer
    vr = svc.validate(data, SCHEMA)
    assert not vr.ok
    assert any("answer" in e for e in vr.errors)


def test_all_or_nothing_unknown_field_rejected():
    data = {"action": "finish", "query": None, "answer": "ok", "extra": 1}
    vr = svc.validate(data, SCHEMA)
    assert not vr.ok
    assert any("additionalProperties" in e or "extra" in e for e in vr.errors)


def test_valid_passes():
    data = {"action": "search_docs", "query": "报销", "answer": None}
    vr = svc.validate(data, SCHEMA)
    assert vr.ok


def test_error_feedback_contains_three_questions():
    fb = svc.error_feedback(["root: extra is not allowed"])
    assert "校验错误" in fb
    assert "extra" in fb


def test_attach_schema_by_capability():
    with_cap = ModelProfile(logical_model="m", provider="p", upstream_model="m",
                            capabilities=frozenset({Capability.STRUCTURED_OUTPUT}))
    without = ModelProfile(logical_model="m", provider="p", upstream_model="m", capabilities=frozenset())
    assert svc.attach_schema(with_cap, SCHEMA) == "json_schema"
    assert svc.attach_schema(without, SCHEMA) == "json_object"
    assert svc.attach_schema(with_cap, None) is None
