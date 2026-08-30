"""主动健康探测（new-api 风格）：短请求探测 → 状态 → 影响路由；管理端点。"""
from __future__ import annotations

import pytest

from app.core.errors import ErrorCode, GatewayError
from app.domain.messages import GatewayMessage
from app.domain.model_request import GatewayRequest
from tests.conftest import get_adapter

H = {"X-API-Key": "test-key"}


def req() -> GatewayRequest:
    return GatewayRequest(
        logical_model="fast-chat",
        messages=[GatewayMessage(role="user", content="health")],
        trace_id="trace-health",
    )


async def test_probe_all_healthy_by_default(container):
    results = await container.health.probe_all()
    assert all(results.values())
    assert len(results) == 4


async def test_unhealthy_blocks_routing(container, adapters):
    for ad in adapters.values():
        ad.set_behavior(healthy=False)
    await container.health.probe_all()
    with pytest.raises(GatewayError) as ei:
        await container.gateway.chat(req())
    assert ei.value.code == ErrorCode.NO_COMPATIBLE_MODEL
    assert "no healthy channel" in ei.value.message


async def test_probe_recovery(container, adapters):
    ad = get_adapter(adapters, "fast-chat")
    ad.set_behavior(healthy=False)
    assert await container.health.probe(ad) is False
    assert container.health.is_healthy(ad.profile) is False
    ad.set_behavior(healthy=True)
    assert await container.health.probe(ad) is True
    result = await container.gateway.chat(req())
    assert result.resolved_model == "fast-chat"


def test_health_check_endpoint(client, adapters):
    get_adapter(adapters, "fast-chat").set_behavior(healthy=False)
    r = client.post("/health/check/fast-chat", headers=H)
    assert r.status_code == 200
    assert r.json()["healthy"] is False
    assert r.json()["probe"] == "short_request"

    r2 = client.get("/models", headers=H)
    by_name = {m["logical_model"]: m for m in r2.json()["models"]}
    assert by_name["fast-chat"]["healthy"] is False
    assert by_name["vision"]["healthy"] is None  # 未探测 → 未知


def test_health_check_endpoint_unknown_model(client):
    r = client.post("/health/check/nope", headers=H)
    assert r.status_code == 404
