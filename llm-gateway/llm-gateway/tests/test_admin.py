"""前端控制台依赖的管理接口：多应用密钥 / 用量聚合 / 网关日志 / 静态页面。"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import make_backoff, make_settings

H = {"X-API-Key": "dev-key"}
H_A = {"X-API-Key": "app-a"}
H_B = {"X-API-Key": "app-b"}


def make_app(profiles, adapters, api_keys=("dev-key", "app-a", "app-b")):
    return create_app(
        settings=make_settings(api_keys=list(api_keys)),
        profiles=profiles,
        adapter_overrides=adapters,
        backoff=make_backoff(),
    )


def _chat(client, headers, trace):
    r = client.post("/chat", json={
        "logical_model": "fast-chat",
        "messages": [{"role": "user", "content": "hi"}],
        "trace_id": trace,
    }, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_admin_api_keys_lists_configured_keys(profiles, adapters):
    client = TestClient(make_app(profiles, adapters))
    r = client.get("/admin/api_keys", headers=H)
    assert r.status_code == 200
    assert r.json()["api_keys"] == ["dev-key", "app-a", "app-b"]


def test_usage_summary_by_client_and_channel(profiles, adapters):
    import hashlib

    client = TestClient(make_app(profiles, adapters))
    _chat(client, H_A, "sum-a1"); _chat(client, H_A, "sum-a2"); _chat(client, H_B, "sum-b1")

    fp = lambda k: hashlib.sha256(k.encode()).hexdigest()[:12]  # 与 AuthService 一致
    by_client = client.get("/admin/usage/summary?group_by=client", headers=H).json()
    assert by_client["group_by"] == "client"
    rows = {r["client"]: r for r in by_client["data"]}
    assert rows[fp("app-a")]["calls"] == 2
    assert rows[fp("app-b")]["calls"] == 1
    assert rows[fp("app-a")]["tokens"] > 0

    by_channel = client.get("/admin/usage/summary?group_by=channel", headers=H).json()
    rows = {r["model"]: r for r in by_channel["data"]}
    assert rows["fast-chat"]["calls"] == 3
    assert rows["fast-chat"]["provider"] == "fake"
    assert "avg_latency_ms" in rows["fast-chat"]

    bad = client.get("/admin/usage/summary?group_by=nope", headers=H)
    assert bad.status_code == 422  # pattern 限制 group_by


def test_admin_logs_recent(profiles, adapters):
    client = TestClient(make_app(profiles, adapters))
    _chat(client, H_A, "log-1")
    r = client.get("/admin/logs?limit=10", headers=H)
    assert r.status_code == 200
    logs = r.json()["logs"]
    assert len(logs) >= 1
    row = logs[0]
    assert row["client_fingerprint"]
    assert row["requested_model"] == "fast-chat"
    assert "created_at" in row and "cost" in row and "latency_ms" in row


def test_admin_requires_auth(profiles, adapters):
    client = TestClient(make_app(profiles, adapters))
    for path in ("/admin/api_keys", "/admin/logs", "/admin/usage/summary"):
        assert client.get(path).status_code == 401


def test_frontend_served_at_ui(profiles, adapters):
    client = TestClient(make_app(profiles, adapters))
    r = client.get("/ui/")
    assert r.status_code == 200
    assert "LLM Gateway" in r.text
    assert r.headers["content-type"].startswith("text/html")
    assert client.get("/ui/app.js").status_code == 200
    assert client.get("/ui/style.css").status_code == 200
    # / 重定向到 /ui/
    assert client.get("/", follow_redirects=False).status_code in (302, 307)


def test_logs_record_fallback_for_observability(profiles, adapters):
    """降级操作进日志：主通道失败 → fallback，日志行带 fallback_from。"""
    from tests.conftest import get_adapter
    from app.core.errors import ErrorCode

    get_adapter(adapters, "fast-chat").set_behavior(
        error_sequence=[ErrorCode.PROVIDER_ERROR, ErrorCode.PROVIDER_ERROR, ErrorCode.PROVIDER_ERROR]
    )
    client = TestClient(make_app(profiles, adapters))
    r = client.post("/chat", json={
        "logical_model": "fast-chat",
        "messages": [{"role": "user", "content": "hi"}],
        "trace_id": "fb-1",
    }, headers=H)
    assert r.status_code == 200
    assert r.json()["fallback_from"] == "fake/fast-chat"
    logs = client.get("/admin/logs?limit=5", headers=H).json()["logs"]
    assert logs[0]["fallback_from"] == "fake/fast-chat"
    assert logs[0]["retries"] == 2
