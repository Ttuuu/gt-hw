"""Prompt 持久化管理：版本 + activate + render + 跨重启持久化（参考 1-7 移植）。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import get_adapter, make_backoff, make_settings

H = {"X-API-Key": "test-key"}


def make_app(tmp_path, profiles, adapters):
    return create_app(
        settings=make_settings(sqlite_path=str(tmp_path / "prompts.db")),
        profiles=profiles,
        adapter_overrides=adapters,
        backoff=make_backoff(),
    )


def test_create_and_render_prompt(tmp_path, profiles, adapters):
    client = TestClient(make_app(tmp_path, profiles, adapters))
    r = client.post("/prompts", json={
        "name": "qa",
        "system_template": "你是问答助手。\n{{context}}",
        "input_schema": {"type": "object", "properties": {"context": {"type": "string"}},
                         "required": ["context"], "additionalProperties": False},
        "changelog": "初版",
    }, headers=H)
    assert r.status_code == 201
    assert r.json()["version"] == "1"  # 自动递增整数版本

    rendered = client.post("/prompts/qa/render", json={"variables": {"context": "资料A"}}, headers=H)
    assert rendered.status_code == 200
    body = rendered.json()
    assert body["version"] == "1"
    assert "资料A" in body["content"]

    got = client.get("/prompts/qa", headers=H)
    assert got.status_code == 200
    assert got.json()["system_template"].startswith("你是问答助手")


def test_version_auto_increment_and_activate(tmp_path, profiles, adapters):
    client = TestClient(make_app(tmp_path, profiles, adapters))
    client.post("/prompts", json={"name": "p", "system_template": "v1"}, headers=H)
    client.post("/prompts", json={"name": "p", "system_template": "v2"}, headers=H)
    assert client.get("/prompts", headers=H).json()["prompts"][0]["version"] == "2"
    # 默认 activate → active 指向最新版本
    got = client.get("/prompts/p", headers=H).json()
    assert got["version"] == "2"
    assert "v2" in got["system_template"]


def test_render_missing_variable_422(tmp_path, profiles, adapters):
    client = TestClient(make_app(tmp_path, profiles, adapters))
    client.post("/prompts", json={
        "name": "qa",
        "system_template": "{{context}}",
        "input_schema": {"type": "object", "properties": {"context": {"type": "string"}},
                         "required": ["context"]},
    }, headers=H)
    r = client.post("/prompts/qa/render", json={"variables": {}}, headers=H)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "missing_prompt_variable"


def test_unknown_prompt_404(tmp_path, profiles, adapters):
    client = TestClient(make_app(tmp_path, profiles, adapters))
    assert client.get("/prompts/nope", headers=H).status_code == 404
    r = client.post("/prompts/nope/render", json={"variables": {}}, headers=H)
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "unknown_prompt_template"


def test_persisted_across_restart(tmp_path, profiles, adapters):
    """持久化：重建应用后 Prompt 仍在，且可被网关 prompt_ref 使用。"""
    client1 = TestClient(make_app(tmp_path, profiles, adapters))
    client1.post("/prompts", json={
        "name": "persist-qa",
        "system_template": "基于 {{doc}} 回答",
        "input_schema": {"type": "object", "properties": {"doc": {"type": "string"}},
                         "required": ["doc"], "additionalProperties": False},
    }, headers=H)

    client2 = TestClient(make_app(tmp_path, profiles, adapters))  # 同 sqlite 文件，模拟重启
    assert client2.get("/prompts/persist-qa", headers=H).status_code == 200

    # 网关调用直接可用持久化 Prompt（prompt_ref）
    r = client2.post("/chat", json={
        "logical_model": "fast-chat",
        "messages": [],
        "prompt_ref": {"name": "persist-qa", "version": "1", "variables": {"doc": "用户手册"}},
    }, headers=H)
    assert r.status_code == 200
    body = r.json()
    assert body["resolved_model"] == "fast-chat"
    calls = client2.get("/trace", params={"trace_id": r.json().get("trace_id", "x")}, headers=H)
    assert calls.status_code == 200


def test_gateway_usage_with_persisted_prompt_trace(tmp_path, profiles, adapters):
    """通过持久化 Prompt 调用后，Trace 里记录 prompt 名称/版本/hash。"""
    client = TestClient(make_app(tmp_path, profiles, adapters))
    client.post("/prompts", json={
        "name": "kb",
        "system_template": "知识库：{{context}}",
        "input_schema": {"type": "object", "properties": {"context": {"type": "string"}},
                         "required": ["context"]},
    }, headers=H)
    r = client.post("/chat", json={
        "logical_model": "fast-chat",
        "messages": [],
        "prompt_ref": {"name": "kb", "version": "1", "variables": {"context": "资料"}},
        "trace_id": "trace-kb",
    }, headers=H)
    assert r.status_code == 200
    trace = client.get("/trace", params={"trace_id": "trace-kb"}, headers=H).json()["calls"]
    assert trace[0]["prompt_name"] == "kb"
    assert trace[0]["prompt_version"] == "1"
    assert trace[0]["prompt_hash"]
