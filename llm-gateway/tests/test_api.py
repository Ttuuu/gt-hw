"""API 集成测试：鉴权 / OpenAI 兼容 / 平台协议 / SSE 流式 / Run 生命周期 / Trace。"""
from __future__ import annotations

import asyncio
import json
from typing import Any

from app.services.runs import RunStatus
from tests.conftest import get_adapter

H = {"X-API-Key": "test-key"}


def chat_body(**kw: Any) -> dict[str, Any]:
    defaults = dict(
        logical_model="fast-chat",
        messages=[{"role": "user", "content": "hello api"}],
        trace_id="trace-api",
    )
    defaults.update(kw)
    return defaults


def seed_run(client, run_id: str, terminal: RunStatus, data: dict[str, Any] | None = None) -> None:
    """直接在 RunStore 播种终态事件（TestClient 下后台任务不推进，重放路径保证确定性）。
    后台任务真实执行行为由 tests/test_runs.py 的真异步用例覆盖。"""
    container = client.app.state.container

    async def _seed() -> None:
        await container.runs.mark_terminal(run_id, terminal, data)

    asyncio.run(_seed())


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert r.json()["models"] == 4


def test_auth_required(client):
    r = client.post("/chat", json=chat_body())
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "auth_error"


def test_chat_endpoint(client):
    r = client.post("/chat", json=chat_body(), headers=H)
    assert r.status_code == 200
    body = r.json()
    assert body["resolved_model"] == "fast-chat"
    assert body["content"].startswith("fake response")


def test_chat_unknown_model(client):
    r = client.post("/chat", json=chat_body(logical_model="nope"), headers=H)
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "unknown_model"


def test_chat_compat_endpoints_removed(client):
    """客户端只保留平台协议 /chat：OpenAI/Anthropic 兼容接口已移除。"""
    r = client.post("/v1/chat/completions", json={
        "model": "fast-chat", "messages": [{"role": "user", "content": "hi"}],
    }, headers=H)
    assert r.status_code == 404
    r2 = client.post("/v1/messages", json={
        "model": "fast-chat", "messages": [{"role": "user", "content": "hi"}], "max_tokens": 10,
    }, headers=H)
    assert r2.status_code == 404


def test_stream_endpoint_sse(client):
    with client.stream("POST", "/stream", json=chat_body(), headers=H) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        lines = list(r.iter_lines())
    assert any("event: delta" in line for line in lines)
    assert any("event: done" in line for line in lines)


def test_trace_endpoint(client):
    client.post("/chat", json=chat_body(trace_id="trace-api"), headers=H)
    r = client.get("/trace", params={"trace_id": "trace-api"}, headers=H)
    assert r.status_code == 200
    calls = r.json()["calls"]
    assert len(calls) == 1
    assert calls[0]["resolved_model"] == "fast-chat"
    # X-API-Key 指纹写入调用记录（应用标识）
    import hashlib
    expected = hashlib.sha256("test-key".encode()).hexdigest()[:12]
    assert calls[0]["client_fingerprint"] == expected


def test_models_endpoint(client):
    r = client.get("/models", headers=H)
    models = {m["logical_model"]: m for m in r.json()["models"]}
    assert models["vision"]["input_modalities"] == ["image", "text"]
    assert models["reasoner"]["thinking_supported"] is True


def test_run_create_and_subscribe(client):
    r = client.post("/runs", json=chat_body(trace_id="trace-run"), headers=H)
    assert r.status_code == 202
    run_id = r.json()["run_id"]
    seed_run(client, run_id, RunStatus.COMPLETED, {"usage": {}})
    events = []
    with client.stream("GET", f"/runs/{run_id}/events", headers=H) as res:
        for line in res.iter_lines():
            if line.startswith("event: "):
                events.append(line.split("event: ", 1)[1])
    assert events[0] == "run.started"
    assert events[-1] == "run.completed"
    assert len([e for e in events if e in ("run.completed", "run.failed", "run.cancelled")]) == 1


def test_run_cancel(client, adapters):
    get_adapter(adapters, "fast-chat").set_behavior(delay=0.3)  # 让 run 在 cancel 时仍处于 running
    r = client.post("/runs", json=chat_body(), headers=H)
    run_id = r.json()["run_id"]
    cr = client.post(f"/runs/{run_id}/cancel", headers=H)
    assert cr.status_code == 200
    assert cr.json()["cancelling"] is True
    seed_run(client, run_id, RunStatus.CANCELLED, {"cancelled_at": "gateway"})
    events = []
    with client.stream("GET", f"/runs/{run_id}/events", headers=H) as res:
        for line in res.iter_lines():
            if line.startswith("event: "):
                events.append(line.split("event: ", 1)[1])
    assert events[-1] == "run.cancelled"


def test_run_events_last_event_id_resume(client):
    """Last-Event-ID 断线重连：从指定 seq 后重放（1.3 章 8.4）。run.started seq=0，跳过它。"""
    r = client.post("/runs", json=chat_body(), headers=H)
    run_id = r.json()["run_id"]
    container = client.app.state.container

    async def _seed() -> None:
        await container.runs.append(run_id, "text.delta", {"delta": "a"})
        await container.runs.mark_terminal(run_id, RunStatus.COMPLETED, {"usage": {}})

    asyncio.run(_seed())
    headers = {**H, "Last-Event-ID": "0"}
    events = []
    with client.stream("GET", f"/runs/{run_id}/events", headers=headers) as res:
        for line in res.iter_lines():
            if line.startswith("event: "):
                events.append(line.split("event: ", 1)[1])
    assert events[0] == "text.delta"          # seq>0 重放，不含 run.started
    assert events[-1] == "run.completed"
