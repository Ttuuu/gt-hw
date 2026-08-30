"""用量记账：Token/Cost/TTFT/Latency 持久化 + reasoning 分项定价 + 查询（PPT6 八节）。"""
from __future__ import annotations

import pytest

from app.domain.result import Usage
from app.services.usage import CallRecord, UsageRepository, UsageService


def test_usage_cost_reasoning_separate_pricing():
    usage = Usage(input_tokens=1_000_000, output_tokens=1_000_000, reasoning_tokens=1_000_000)
    price = {"input": 0.001, "output": 0.002, "reasoning": 0.0008}
    cost = usage.cost(price)
    assert cost == pytest.approx(0.001 + 0.002 + 0.0008)


def test_record_and_query_trace(tmp_path):
    repo = UsageRepository(str(tmp_path / "usage.db"))
    svc = UsageService(repo)
    svc.record(CallRecord(
        trace_id="t1", requested_model="fast-chat", resolved_model="reasoner", provider="fake",
        prompt_name="kb-qa", prompt_version="2.1.0", prompt_hash="abc123",
        input_tokens=100, output_tokens=50, reasoning_tokens=30, cost=0.01,
        ttft_ms=120.0, latency_ms=900.0, attempts=2, retries=1, fallback_from="fast-chat",
        finish_reason="stop", status="ok",
        rejection_reasons=[{"candidate": "vision", "reason": "modality_mismatch(input)"}],
    ))
    calls = svc.query_trace("t1")
    assert len(calls) == 1
    row = calls[0]
    assert row["resolved_model"] == "reasoner"
    assert row["reasoning_tokens"] == 30
    assert row["prompt_version"] == "2.1.0"
    assert row["rejection_reasons"][0]["reason"] == "modality_mismatch(input)"
    assert row["ttft_ms"] == 120.0


def test_metrics_summary(tmp_path):
    svc = UsageService(UsageRepository(str(tmp_path / "m.db")))
    svc.record(CallRecord(trace_id="a", requested_model="m", resolved_model="m", provider="p", cost=1.0, input_tokens=100))
    svc.record(CallRecord(trace_id="b", requested_model="m", resolved_model="m", provider="p", cost=2.0, input_tokens=200, status="failed", error_code="provider_error"))
    m = svc.metrics()
    assert m["calls"] == 2
    assert m["total_cost"] == pytest.approx(3.0)
    assert m["failed"] == 1
    assert m["total_tokens"] == 300


def test_failed_call_has_error_code(tmp_path):
    svc = UsageService(UsageRepository())
    svc.record(CallRecord(trace_id="e", requested_model="m", resolved_model="m", provider="p",
                          status="failed", error_code="provider_error"))
    row = svc.query_trace("e")[0]
    assert row["error_code"] == "provider_error"
    assert row["status"] == "failed"


def test_client_fingerprint_recorded(tmp_path):
    svc = UsageService(UsageRepository())
    svc.record(CallRecord(trace_id="f", requested_model="m", resolved_model="m", provider="p",
                          client_fingerprint="abc123"))
    row = svc.query_trace("f")[0]
    assert row["client_fingerprint"] == "abc123"
