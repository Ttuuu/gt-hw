from __future__ import annotations

from pathlib import Path

from guarded_harness.completion import CompletionGate
from guarded_harness.state_store import StateStore
from guarded_harness.types import Budget, TaskConfig


def make_state(tmp_path: Path, name: str = "demo"):
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    (workspace / "src").mkdir(exist_ok=True)
    (workspace / "src" / "auth.py").write_text("def login(): pass\n", encoding="utf-8")
    store = StateStore(tmp_path / "runs")
    state = store.create_run(name, "task", workspace, Budget(max_steps=5, max_tool_calls=10, max_seconds=30))
    return state, store


def test_understand_requires_artifact_and_existing_source_references(tmp_path: Path):
    state, store = make_state(tmp_path, "understand")
    task = TaskConfig(
        name="understand",
        description="understand",
        allowed_write=("artifacts/**",),
        deliverables=("artifacts/login-flow.md",),
        completion_mode="understand",
        max_steps=5,
        max_tool_calls=10,
        max_seconds=30,
    )
    gate = CompletionGate(store)
    state.evidence.append({"kind": "source_ref", "path": "src/auth.py"})

    missing = gate.verify(state, task)
    assert missing.ok is False
    assert "deliverable exists" in " ".join(missing.missing)

    artifact = Path(state.workspace) / "artifacts" / "login-flow.md"
    artifact.parent.mkdir(parents=True)
    artifact.write_text("# Login flow\n", encoding="utf-8")
    assert gate.verify(state, task).ok is True


def test_fix_tests_requires_fresh_successful_test_evidence(tmp_path: Path):
    state, store = make_state(tmp_path, "fix_tests")
    task = TaskConfig(
        name="fix_tests",
        description="fix",
        allowed_write=("src/**", "tests/generated/**"),
        denied_write=("tests/**",),
        deliverables=("artifacts/fix.md",),
        completion_mode="fix_tests",
        max_steps=5,
        max_tool_calls=10,
        max_seconds=30,
    )
    gate = CompletionGate(store)
    artifact = Path(state.workspace) / "artifacts" / "fix.md"
    artifact.parent.mkdir(parents=True)
    artifact.write_text("# fixed\n", encoding="utf-8")
    state.evidence.append(
        {
            "kind": "test",
            "exit_code": 0,
            "workspace_version": "stale-version",
            "command": ["python", "-m", "pytest"],
        }
    )

    result = gate.verify(state, task)
    assert result.ok is False
    assert any("workspace" in item for item in result.missing)

    state.evidence[-1]["workspace_version"] = state.workspace_version
    assert gate.verify(state, task).ok is True


def test_final_answer_without_deliverable_cannot_complete(tmp_path: Path):
    from guarded_harness.harness import GuardedHarness
    from guarded_harness.model import ScriptedModel
    from guarded_harness.tools import build_demo_tools
    from guarded_harness.types import RunStatus, TaskConfig

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    task = TaskConfig(
        name="understand",
        description="understand",
        allowed_write=("artifacts/**",),
        deliverables=("artifacts/login-flow.md",),
        completion_mode="understand",
        max_steps=3,
        max_tool_calls=10,
        max_seconds=30,
    )
    harness = GuardedHarness(
        workspace=workspace,
        task_config=task,
        model=ScriptedModel([{"tool": "final_answer", "args": {"answer": "pretend done"}}]),
        tools=build_demo_tools(workspace),
        runs_root=tmp_path / "runs",
    )
    result = harness.run("write docs")
    assert result.status is not RunStatus.COMPLETED
    events = harness.audit_events(result.run_id)
    checks = [event for event in events if event["event_type"] == "completion_check"]
    assert checks and checks[-1]["ok"] is False
    assert any("deliverable" in item for item in checks[-1]["missing"])
