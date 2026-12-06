from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from guarded_harness.harness import GuardedHarness
from guarded_harness.model import ScriptedModel
from guarded_harness.tools import build_demo_tools
from guarded_harness.types import RunStatus, StopReason, TaskConfig


def make_task() -> TaskConfig:
    return TaskConfig(
        name="demo",
        description="demo",
        allowed_write=("src/**", "artifacts/**"),
        denied_write=("tests/**",),
        approval_tools=frozenset({"write_file", "apply_patch", "run_test", "run_command"}),
        max_steps=6,
        max_tool_calls=20,
        max_seconds=30,
        completion_mode="none",
    )


def write_then_final_model() -> ScriptedModel:
    return ScriptedModel(
        [
            {"tool": "write_file", "args": {"path": "src/out.py", "content": "x = 2\n"}},
            {"tool": "final_answer", "args": {"answer": "done"}},
        ]
    )


def test_harness_pauses_for_approval_and_resumes_pending_call_without_second_llm_turn(tmp_path: Path):
    workspace = tmp_path / "workspace"
    (workspace / "src").mkdir(parents=True)
    (workspace / "src" / "out.py").write_text("x = 1\n", encoding="utf-8")
    harness = GuardedHarness(
        workspace=workspace,
        task_config=make_task(),
        model=write_then_final_model(),
        tools=build_demo_tools(workspace),
        runs_root=tmp_path / "runs",
    )

    paused = harness.run("write a file")
    assert paused.status is RunStatus.WAITING_APPROVAL
    assert paused.approval_id
    assert (workspace / "src" / "out.py").read_text(encoding="utf-8") == "x = 1\n"

    harness.approve(paused.run_id, paused.approval_id, actor="tester")
    resumed = harness.resume(paused.run_id)

    assert resumed.status is RunStatus.COMPLETED
    assert (workspace / "src" / "out.py").read_text(encoding="utf-8") == "x = 2\n"
    assert resumed.output == "done"

    audit = (tmp_path / "runs" / paused.run_id / "audit.jsonl").read_text(encoding="utf-8")
    assert "approval" in audit
    assert "execution" in audit


def test_harness_stops_at_max_steps_without_fake_completion(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    model = ScriptedModel([{"tool": "read_file", "args": {"path": "missing.txt"}}] * 4)
    task = make_task()
    task.max_steps = 2
    harness = GuardedHarness(
        workspace=workspace,
        task_config=task,
        model=model,
        tools=build_demo_tools(workspace),
        runs_root=tmp_path / "runs",
    )

    result = harness.run("loop")

    assert result.status is RunStatus.STOPPED
    assert result.stop_reason is StopReason.MAX_STEPS
    state = json.loads((tmp_path / "runs" / result.run_id / "state.json").read_text(encoding="utf-8"))
    assert state["status"] == "stopped"


def test_approval_wait_does_not_consume_time_budget(tmp_path: Path):
    workspace = tmp_path / "workspace"
    (workspace / "src").mkdir(parents=True)
    (workspace / "src" / "out.py").write_text("x = 1\n", encoding="utf-8")
    task = make_task()
    task.max_seconds = 60
    harness = GuardedHarness(
        workspace=workspace,
        task_config=task,
        model=write_then_final_model(),
        tools=build_demo_tools(workspace),
        runs_root=tmp_path / "runs",
    )

    paused = harness.run("write a file")
    assert paused.status is RunStatus.WAITING_APPROVAL
    state = harness.store.load(paused.run_id)
    assert state.budget.paused_since is not None

    now = datetime.now(UTC)
    state.budget.started_at = (now - timedelta(seconds=600)).isoformat()
    state.budget.paused_since = (now - timedelta(seconds=590)).isoformat()
    state.budget.paused_seconds = 0
    harness.store.save(state)

    harness.approve(paused.run_id, paused.approval_id, actor="tester")
    resumed = harness.resume(paused.run_id)

    assert resumed.status is RunStatus.COMPLETED
    assert (workspace / "src" / "out.py").read_text(encoding="utf-8") == "x = 2\n"
    completed = harness.store.load(paused.run_id)
    assert completed.budget.paused_seconds >= 590
    assert completed.budget.paused_since is not None
