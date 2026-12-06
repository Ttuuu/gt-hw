from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from guarded_harness.checkpoint import CheckpointStore
from guarded_harness.state_store import StateStore
from guarded_harness.types import Budget, RunStatus, StopReason


def test_checkpoint_contains_required_fields_and_round_trips(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = StateStore(tmp_path / "runs")
    state = store.create_run("fix", "fix task", workspace, Budget(max_steps=5, max_tool_calls=10, max_seconds=30))
    state.plan = ["read", "patch", "test"]
    state.evidence.append({"kind": "source", "path": "src/app.py"})
    state.pending_approval = {"approval_id": "appr-1"}
    store.save(state)

    checkpoints = CheckpointStore(store.run_dir(state.run_id))
    path = checkpoints.save(state, memory_steps=[{"kind": "TaskStep", "task": "fix task"}])
    loaded = checkpoints.load(state.run_id)

    assert path.exists()
    assert loaded["state"]["run_id"] == state.run_id
    assert loaded["state"]["plan"] == ["read", "patch", "test"]
    assert loaded["state"]["evidence"] == [{"kind": "source", "path": "src/app.py"}]
    assert loaded["state"]["pending_approval"] == {"approval_id": "appr-1"}
    assert checkpoints.verify(loaded) is True


def test_checkpoint_detects_tampering(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = StateStore(tmp_path / "runs")
    state = store.create_run("fix", "fix task", workspace, Budget(max_steps=5, max_tool_calls=10, max_seconds=30))
    checkpoints = CheckpointStore(store.run_dir(state.run_id))
    path = checkpoints.save(state, memory_steps=[])
    data = path.read_text(encoding="utf-8").replace(state.run_id, "tampered")
    path.write_text(data, encoding="utf-8")

    assert checkpoints.verify(checkpoints.load(state.run_id)) is False


def test_unknown_result_blocks_automatic_replay(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = StateStore(tmp_path / "runs")
    state = store.create_run("fix", "fix task", workspace, Budget(max_steps=5, max_tool_calls=10, max_seconds=30))

    store.record_call_started(state, "fp-write", "call-1", tool_name="write_file", arguments={"path": "a.txt"})
    store.mark_interrupted(state)
    loaded = store.load(state.run_id)

    assert loaded.status is RunStatus.WAITING_RECOVERY
    assert loaded.stop_reason == StopReason.UNKNOWN_RESULT
    assert loaded.transactions["call-1"]["status"] == "started"


def test_workspace_change_invalidates_checkpoint_workspace_version(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "a.txt").write_text("one", encoding="utf-8")
    store = StateStore(tmp_path / "runs")
    state = store.create_run("fix", "fix task", workspace, Budget(max_steps=5, max_tool_calls=10, max_seconds=30))
    old_version = state.workspace_version
    (workspace / "a.txt").write_text("two", encoding="utf-8")

    assert store.workspace_version(workspace) != old_version


def test_budget_elapsed_excludes_paused_intervals():
    started = datetime(2026, 1, 1, tzinfo=UTC)
    budget = Budget(max_seconds=30, started_at=started.isoformat())

    budget.pause_clock(started + timedelta(seconds=10))
    assert budget.elapsed_seconds(started + timedelta(seconds=20)) == 10

    budget.resume_clock(started + timedelta(seconds=70))
    assert budget.paused_seconds == 60
    assert budget.elapsed_seconds(started + timedelta(seconds=75)) == 15


def test_write_result_persistence_failure_requires_recovery_and_does_not_replay(tmp_path: Path):
    from guarded_harness.harness import GuardedHarness
    from guarded_harness.model import ScriptedModel
    from guarded_harness.tools import build_demo_tools
    from guarded_harness.types import TaskConfig

    workspace = tmp_path / "workspace"
    (workspace / "src").mkdir(parents=True)
    target = workspace / "src" / "out.py"
    target.write_text("x = 1\n", encoding="utf-8")
    task = TaskConfig(
        name="demo",
        description="demo",
        allowed_write=("src/**",),
        denied_write=("tests/**",),
        max_steps=4,
        max_tool_calls=10,
        max_seconds=30,
        completion_mode="none",
    )
    harness = GuardedHarness(
        workspace=workspace,
        task_config=task,
        model=ScriptedModel(
            [
                {"tool": "write_file", "args": {"path": "src/out.py", "content": "x = 2\n"}},
                {"tool": "final_answer", "args": {"answer": "done"}},
            ]
        ),
        tools=build_demo_tools(workspace),
        runs_root=tmp_path / "runs",
    )
    paused = harness.run("write")
    harness.approve(paused.run_id, paused.approval_id, actor="tester")

    original_finish = harness.store.record_call_finished
    harness.store.record_call_finished = lambda *args, **kwargs: (_ for _ in ()).throw(OSError("simulated crash"))
    try:
        crashed = harness.resume(paused.run_id)
    finally:
        harness.store.record_call_finished = original_finish

    assert crashed.status is RunStatus.WAITING_RECOVERY
    assert crashed.stop_reason == StopReason.UNKNOWN_RESULT
    assert target.read_text(encoding="utf-8") == "x = 2\n"

    loaded = harness.store.load(paused.run_id)
    assert loaded.transactions["call-1"]["status"] == "started"
    resumed = harness.resume(paused.run_id)
    assert resumed.status is RunStatus.WAITING_RECOVERY
    assert target.read_text(encoding="utf-8") == "x = 2\n"


def test_workspace_change_after_approval_invalidates_the_approval(tmp_path: Path):
    from guarded_harness.harness import GuardedHarness
    from guarded_harness.model import ScriptedModel
    from guarded_harness.tools import build_demo_tools
    from guarded_harness.types import TaskConfig

    workspace = tmp_path / "workspace"
    (workspace / "src").mkdir(parents=True)
    (workspace / "src" / "out.py").write_text("x = 1\n", encoding="utf-8")
    (workspace / "src" / "other.py").write_text("y = 1\n", encoding="utf-8")
    task = TaskConfig(
        name="demo",
        description="demo",
        allowed_write=("src/**",),
        denied_write=("tests/**",),
        max_steps=4,
        max_tool_calls=10,
        max_seconds=30,
        completion_mode="none",
    )
    harness = GuardedHarness(
        workspace=workspace,
        task_config=task,
        model=ScriptedModel([{"tool": "write_file", "args": {"path": "src/out.py", "content": "x = 2\n"}}]),
        tools=build_demo_tools(workspace),
        runs_root=tmp_path / "runs",
    )
    paused = harness.run("write")
    harness.approve(paused.run_id, paused.approval_id, actor="tester")

    (workspace / "src" / "other.py").write_text("y = 2\n", encoding="utf-8")
    resumed = harness.resume(paused.run_id)

    assert resumed.status is RunStatus.WAITING_RECOVERY
    assert resumed.stop_reason == StopReason.STALE_APPROVAL
    assert (workspace / "src" / "out.py").read_text(encoding="utf-8") == "x = 1\n"


def test_resume_rejects_tampered_checkpoint_before_model_or_tool_execution(tmp_path: Path):
    from guarded_harness.harness import GuardedHarness
    from guarded_harness.model import ScriptedModel
    from guarded_harness.tools import build_demo_tools
    from guarded_harness.types import TaskConfig

    workspace = tmp_path / "workspace"
    (workspace / "src").mkdir(parents=True)
    target = workspace / "src" / "out.py"
    target.write_text("x = 1\n", encoding="utf-8")
    task = TaskConfig(
        name="demo",
        description="demo",
        allowed_write=("src/**",),
        max_steps=4,
        max_tool_calls=10,
        max_seconds=30,
        completion_mode="none",
    )
    harness = GuardedHarness(
        workspace=workspace,
        task_config=task,
        model=ScriptedModel([{"tool": "write_file", "args": {"path": "src/out.py", "content": "x = 2\n"}}]),
        tools=build_demo_tools(workspace),
        runs_root=tmp_path / "runs",
    )
    paused = harness.run("write")
    harness.approve(paused.run_id, paused.approval_id, actor="tester")

    checkpoint = sorted((tmp_path / "runs" / paused.run_id / "checkpoints").glob("step-*.json"))[-1]
    checkpoint.write_text(checkpoint.read_text(encoding="utf-8").replace(paused.run_id, "tampered"), encoding="utf-8")

    resumed = harness.resume(paused.run_id)
    assert resumed.status is RunStatus.WAITING_RECOVERY
    assert target.read_text(encoding="utf-8") == "x = 1\n"
