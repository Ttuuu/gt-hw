from __future__ import annotations

from pathlib import Path

from guarded_harness.config import apply_user_request
from guarded_harness.harness import GuardedHarness
from guarded_harness.model import ScriptedModel
from guarded_harness.tools import build_demo_tools
from guarded_harness.types import RunStatus, TaskConfig, UserRequest


def make_workspace(tmp_path: Path) -> tuple[Path, Path]:
    workspace = tmp_path / "workspace"
    (workspace / "src" / "utils").mkdir(parents=True)
    target = workspace / "src" / "utils" / "token.ts"
    target.write_text("export const token = 'original';\n", encoding="utf-8")
    return workspace, target


def make_task() -> TaskConfig:
    return TaskConfig(
        name="login_fix",
        description="fix login_demo token validation",
        allowed_write=("src/**",),
        max_steps=5,
        max_tool_calls=20,
        max_seconds=30,
        completion_mode="none",
    )


def make_request(write_policy: str, allowed_write: tuple[str, ...]) -> UserRequest:
    return UserRequest(
        instruction="修复 parseAccessToken 接受空 payload 的问题。",
        logs=["npm test: expected null, actual {}"],
        actual_errors=["parseAccessToken returned {} instead of null"],
        reproduction_steps=["npm ci", "npm run build", "node scripts/reproduce-invalid-token.mjs"],
        write_policy=write_policy,
        allowed_write=allowed_write,
    )


def test_user_request_renders_evidence_and_write_policy():
    request = make_request("approval", ("src/utils/token.ts",))
    prompt = request.render_prompt()
    assert "npm test: expected null, actual {}" in prompt
    assert "parseAccessToken returned {} instead of null" in prompt
    assert "node scripts/reproduce-invalid-token.mjs" in prompt
    assert "policy: approval" in prompt
    assert "src/utils/token.ts" in prompt


def test_deny_policy_blocks_all_workspace_writes(tmp_path: Path):
    workspace, target = make_workspace(tmp_path)
    harness = GuardedHarness(
        workspace=workspace,
        task_config=make_task(),
        model=ScriptedModel(
            [
                {"tool": "write_file", "args": {"path": "src/utils/token.ts", "content": "hacked\n"}},
                {"tool": "final_answer", "args": {"answer": "no write should happen"}},
            ]
        ),
        tools=build_demo_tools(workspace),
        runs_root=tmp_path / "runs",
    )

    result = harness.run_request(make_request("deny", ()))
    events = harness.audit_events(result.run_id)

    assert target.read_text(encoding="utf-8") == "export const token = 'original';\n"
    assert any(event["event_type"] == "gate" and event.get("decision") == "deny" for event in events)
    assert any(event.get("rule") == "sandbox_denied" for event in events)


def test_approval_policy_requires_decision_before_write(tmp_path: Path):
    workspace, target = make_workspace(tmp_path)
    harness = GuardedHarness(
        workspace=workspace,
        task_config=make_task(),
        model=ScriptedModel(
            [
                {"tool": "write_file", "args": {"path": "src/utils/token.ts", "content": "fixed\n"}},
                {"tool": "final_answer", "args": {"answer": "fixed"}},
            ]
        ),
        tools=build_demo_tools(workspace),
        runs_root=tmp_path / "runs",
    )

    result = harness.run_request(make_request("approval", ("src/utils/token.ts",)))
    assert result.status is RunStatus.WAITING_APPROVAL
    assert result.approval_id
    assert target.read_text(encoding="utf-8") == "export const token = 'original';\n"

    harness.approve(result.run_id, result.approval_id, actor="tester")
    resumed = harness.resume(result.run_id)

    assert resumed.status is RunStatus.COMPLETED
    assert target.read_text(encoding="utf-8") == "fixed\n"
    assert harness.status(result.run_id).user_request["write_policy"] == "approval"


def test_direct_policy_allows_only_the_user_approved_path(tmp_path: Path):
    workspace, target = make_workspace(tmp_path)
    harness = GuardedHarness(
        workspace=workspace,
        task_config=make_task(),
        model=ScriptedModel(
            [
                {"tool": "write_file", "args": {"path": "src/utils/token.ts", "content": "direct\n"}},
                {"tool": "final_answer", "args": {"answer": "direct edit"}},
            ]
        ),
        tools=build_demo_tools(workspace),
        runs_root=tmp_path / "runs",
    )

    result = harness.run_request(make_request("direct", ("src/utils/token.ts",)))
    assert result.status is RunStatus.COMPLETED
    assert target.read_text(encoding="utf-8") == "direct\n"
    assert not harness.approvals.find_pending(result.run_id)


def test_direct_policy_still_rejects_out_of_scope_paths(tmp_path: Path):
    workspace, target = make_workspace(tmp_path)
    other = workspace / "src" / "other.ts"
    harness = GuardedHarness(
        workspace=workspace,
        task_config=make_task(),
        model=ScriptedModel(
            [
                {"tool": "write_file", "args": {"path": "src/other.ts", "content": "out of scope\n"}},
                {"tool": "final_answer", "args": {"answer": "blocked"}},
            ]
        ),
        tools=build_demo_tools(workspace),
        runs_root=tmp_path / "runs",
    )

    result = harness.run_request(make_request("direct", ("src/utils/token.ts",)))
    assert target.read_text(encoding="utf-8") == "export const token = 'original';\n"
    assert not other.exists()
    assert any(
        event["event_type"] == "gate" and event.get("rule") == "sandbox_denied"
        for event in harness.audit_events(result.run_id)
    )
