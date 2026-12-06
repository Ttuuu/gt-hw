from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from guarded_harness.audit import AuditLog
from guarded_harness.gate import Gate
from guarded_harness.sandbox import Sandbox
from guarded_harness.state_store import ApprovalStore, StateStore
from guarded_harness.tools import HarnessTool
from guarded_harness.types import Budget, GateDecisionType, TaskConfig


@pytest.fixture()
def setup(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "src").mkdir()
    (workspace / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    task = TaskConfig(
        name="demo",
        description="demo",
        allowed_write=("src/**", "artifacts/**"),
        denied_write=("tests/**",),
        allowed_commands=(("python", "-m", "pytest"),),
        approval_tools=frozenset({"write_file", "apply_patch", "run_test", "run_command"}),
        max_steps=5,
        max_tool_calls=10,
        max_seconds=30,
    )
    store = StateStore(tmp_path / "runs")
    state = store.create_run("demo", "demo task", workspace, Budget(max_steps=5, max_tool_calls=10, max_seconds=30))
    sandbox = Sandbox(workspace, task)
    approvals = ApprovalStore(tmp_path / "runs")
    audit = AuditLog(store.run_dir(state.run_id) / "audit.jsonl")
    gate = Gate(sandbox=sandbox, task=task, store=store, approvals=approvals, audit=audit)
    calls = []
    tool = HarnessTool(
        name="read_file",
        description="read",
        input_schema={
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
            "additionalProperties": False,
        },
        handler=lambda path: calls.append(path) or {"ok": True, "path": path},
    )
    return state, task, store, sandbox, approvals, audit, gate, tool, calls


def test_gate_rejects_missing_or_wrong_types_before_execution(setup):
    state, _, _, _, _, _, gate, tool, calls = setup

    missing = gate.evaluate(state, tool, {}, tool_call_id="call-1", step=1)
    wrong = gate.evaluate(state, tool, {"path": 42}, tool_call_id="call-2", step=1)

    assert missing.decision is GateDecisionType.DENY
    assert wrong.decision is GateDecisionType.DENY
    assert missing.started is False and wrong.started is False
    assert calls == []


def test_gate_blocks_third_duplicate_after_two_executions(setup):
    state, _, store, _, _, _, gate, tool, _ = setup
    args = {"path": "src/app.py"}

    for idx in (1, 2):
        decision = gate.evaluate(state, tool, args, tool_call_id=f"call-{idx}", step=1)
        assert decision.decision is GateDecisionType.ALLOW
        store.record_call_started(state, decision.fingerprint, f"call-{idx}")
        store.record_call_finished(state, decision.fingerprint, f"call-{idx}", {"ok": True})

    third = gate.evaluate(state, tool, args, tool_call_id="call-3", step=1)
    assert third.decision is GateDecisionType.DENY
    assert third.error_code == "DUPLICATE_CALL"


def test_gate_requires_approval_for_write_and_rejects_replay_after_success(setup):
    state, _, store, _, approvals, _, gate, tool, _ = setup
    write_tool = HarnessTool(
        name="write_file",
        description="write",
        input_schema={
            "type": "object",
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"],
            "additionalProperties": False,
        },
        handler=lambda path, content: {"ok": True, "path": path},
        mutating=True,
        requires_approval=True,
    )
    args = {"path": "src/app.py", "content": "x = 2\n"}

    first = gate.evaluate(state, write_tool, args, tool_call_id="call-1", step=1)
    assert first.decision is GateDecisionType.REQUIRE_APPROVAL
    assert first.approval_id

    req = approvals.load(state.run_id, first.approval_id)
    assert req["status"] == "pending"
    assert not (Path(state.workspace) / "src/app.py").read_text(encoding="utf-8").startswith("x = 2")

    approvals.decide(state.run_id, first.approval_id, "approve", actor="tester")
    approved = gate.evaluate(state, write_tool, args, tool_call_id="call-1", step=1)
    assert approved.decision is GateDecisionType.ALLOW

    store.record_call_started(state, approved.fingerprint, "call-1")
    store.record_call_finished(state, approved.fingerprint, "call-1", {"ok": True})
    replay = gate.evaluate(state, write_tool, args, tool_call_id="call-2", step=1)
    assert replay.decision is GateDecisionType.DENY
    assert replay.error_code == "ALREADY_APPLIED"


def test_repeatable_verification_call_can_run_after_workspace_changes(setup):
    state, task, store, sandbox, approvals, audit, _, _, _ = setup
    gate = Gate(
        sandbox=sandbox,
        task=replace(task, approval_tools=frozenset(), approval_required=False),
        store=store,
        approvals=approvals,
        audit=audit,
    )
    tool = HarnessTool(
        name="run_test",
        description="run tests",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        handler=lambda: {"ok": True},
        mutating=False,
        requires_approval=False,
        repeatable=True,
    )

    first = gate.evaluate(state, tool, {}, tool_call_id="test-1", step=1)
    assert first.decision is GateDecisionType.ALLOW
    store.record_call_started(state, first.fingerprint, "test-1")
    store.record_call_finished(state, first.fingerprint, "test-1", {"ok": True})

    state.workspace_version = "changed-workspace-version"
    second = gate.evaluate(state, tool, {}, tool_call_id="test-2", step=2)
    assert second.decision is GateDecisionType.ALLOW
