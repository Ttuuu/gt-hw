from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

from .config import load_task_config, task_names
from .harness import GuardedHarness
from .model import ScriptedModel, build_model
from .tools import build_tools
from .types import HarnessResult, RunStatus, TaskConfig, UserRequest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="guarded-harness", description="Recoverable guarded coding harness")
    parser.add_argument("--runs-root", default="runs", help="Directory for persistent run state")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="Start a guarded run")
    run.add_argument("task", help="Task name from the selected task config")
    run.add_argument("prompt", nargs="?")
    run.add_argument("--request-file", help="JSON UserRequest with instruction, evidence and write policy")
    run.add_argument("--workspace", required=True)
    run.add_argument("--model", choices=["fake", "openai"], default="fake")
    run.add_argument("--script-file", help="JSON file for fake model script")
    run.add_argument("--run-id")
    run.add_argument("--config-file")
    run.add_argument("--tools-root", help="Unused compatibility option")

    status = sub.add_parser("status", help="Show run state")
    status.add_argument("run_id")

    approve = sub.add_parser("approve", help="Record approval for a pending action")
    approve.add_argument("run_id")
    approve.add_argument("approval_id")
    approve.add_argument("--actor", required=True)
    approve.add_argument("--reason")
    approve.add_argument("--config-file")

    reject = sub.add_parser("reject", help="Reject a pending action")
    reject.add_argument("run_id")
    reject.add_argument("approval_id")
    reject.add_argument("--actor", required=True)
    reject.add_argument("--reason")
    reject.add_argument("--config-file")

    resume = sub.add_parser("resume", help="Validate and continue a paused run")
    resume.add_argument("run_id")
    resume.add_argument("--model", choices=["fake", "openai"], default="openai")
    resume.add_argument("--script-file")
    resume.add_argument("--config-file")

    audit = sub.add_parser("audit", help="Print append-only audit events")
    audit.add_argument("run_id")
    audit.add_argument("--tool-call-id")

    evaluate = sub.add_parser("eval", help="Run deterministic evaluation samples")
    evaluate.add_argument("--samples-root", default="samples")
    evaluate.add_argument("--auto-approve", action="store_true")
    evaluate.add_argument("--output-dir")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    runs_root = Path(args.runs_root).resolve()

    if args.command == "run":
        return _cmd_run(args, runs_root)
    if args.command == "status":
        from .state_store import StateStore

        state = StateStore(runs_root).load(args.run_id)
        print(json.dumps(state.to_dict(), ensure_ascii=False, indent=2, default=str))
        return 0
    if args.command in {"approve", "reject"}:
        task = _default_task_for_runs(runs_root, args.run_id, args.config_file)
        workspace = har_path_from_runs(runs_root, args.run_id)
        harness = GuardedHarness(
            workspace=workspace,
            task_config=task,
            model=ScriptedModel([]),
            tools=build_tools(workspace, task),
            runs_root=runs_root,
        )
        if args.command == "approve":
            request = harness.approve(args.run_id, args.approval_id, actor=args.actor, reason=args.reason)
        else:
            request = harness.reject(args.run_id, args.approval_id, actor=args.actor, reason=args.reason)
        print(json.dumps(request, ensure_ascii=False, indent=2, default=str))
        return 0
    if args.command == "resume":
        task = _default_task_for_runs(runs_root, args.run_id, args.config_file)
        workspace = har_path_from_runs(runs_root, args.run_id)
        model = _load_resume_model(args)
        harness = GuardedHarness(
            workspace=workspace,
            task_config=task,
            model=model,
            tools=build_tools(workspace, task),
            runs_root=runs_root,
        )
        result = harness.resume(args.run_id)
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2, default=str))
        return _exit_for_result(result)
    if args.command == "audit":
        from .audit import AuditLog
        from .state_store import StateStore

        state = StateStore(runs_root).load(args.run_id)
        events = AuditLog(StateStore(runs_root).run_dir(args.run_id) / "audit.jsonl").trace(
            args.run_id, args.tool_call_id
        )
        print(json.dumps(events, ensure_ascii=False, indent=2, default=str))
        return 0
    if args.command == "eval":
        return _cmd_eval(args, runs_root)
    parser.error("unknown command")
    return 2


def _cmd_run(args: argparse.Namespace, runs_root: Path) -> int:
    task = load_task_config(args.task, args.config_file)
    workspace = Path(args.workspace).resolve()
    model = _load_model(args)
    harness = GuardedHarness(
        workspace=workspace,
        task_config=task,
        model=model,
        tools=build_tools(workspace, task),
        runs_root=runs_root,
        run_id=args.run_id,
    )
    if not hasattr(model, "generate") or (model.__class__.__name__ == "ScriptedModel" and not model.script):
        raise SystemExit("fake mode requires --script-file with at least one scripted tool call")
    request = None
    if args.request_file:
        request = UserRequest.from_dict(json.loads(Path(args.request_file).read_text(encoding="utf-8")))
    if request is not None:
        result = harness.run_request(request)
    else:
        if not args.prompt:
            parser_error = SystemExit("run requires a prompt or --request-file")
            raise parser_error
        result = harness.run(args.prompt)
    print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2, default=str))
    return _exit_for_result(result)


def _load_resume_model(args: argparse.Namespace):
    if args.model == "openai":
        return build_model("openai")
    if args.script_file:
        return ScriptedModel(json.loads(Path(args.script_file).read_text(encoding="utf-8")))
    return ScriptedModel([])


def _load_model(args: argparse.Namespace):
    if args.model == "openai":
        return build_model("openai")
    if not args.script_file:
        return ScriptedModel([])
    script = json.loads(Path(args.script_file).read_text(encoding="utf-8"))
    return ScriptedModel(script)


def _cmd_eval(args: argparse.Namespace, runs_root: Path) -> int:
    samples_root = Path(args.samples_root).resolve()
    eval_root = Path(args.output_dir).resolve() if args.output_dir else runs_root / f"eval-{uuid.uuid4().hex[:8]}"
    eval_root.mkdir(parents=True, exist_ok=True)
    reports: list[dict[str, Any]] = []

    for task_name in ("understand", "fix_tests"):
        task = load_task_config(task_name)
        workspace = eval_root / "workspaces" / task_name
        _copy_sample(samples_root / "login_demo", workspace)
        _init_git(workspace)
        script = _eval_script(task_name)
        model = ScriptedModel(script)
        harness = GuardedHarness(
            workspace=workspace,
            task_config=task,
            model=model,
            tools=build_tools(workspace, task),
            runs_root=eval_root / "runs",
        )
        result = harness.run(_eval_prompt(task_name))
        while result.status is RunStatus.WAITING_APPROVAL and args.auto_approve:
            if not result.approval_id:
                break
            harness.approve(result.run_id, result.approval_id, actor="eval-auto")
            result = harness.resume(result.run_id)
        reports.append(
            {
                "task": task_name,
                "run": result.to_dict(),
                "workspace": str(workspace),
                "audit_path": str(eval_root / "runs" / result.run_id / "audit.jsonl"),
            }
        )

    report = {"eval_root": str(eval_root), "tasks": reports}
    (eval_root / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    lines = ["# Guarded Harness Eval", ""]
    for item in reports:
        run = item["run"]
        lines.extend(
            [
                f"## {item['task']}",
                f"- run_id: `{run['run_id']}`",
                f"- status: `{run['status']}`",
                f"- stop_reason: `{run['stop_reason']}`",
                f"- workspace: `{item['workspace']}`",
                f"- audit: `{item['audit_path']}`",
                "",
            ]
        )
    (eval_root / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 0 if all(item["run"]["status"] == "completed" for item in reports) else 1


def _copy_sample(source: Path, destination: Path) -> None:
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(source, destination)


def _init_git(workspace: Path) -> None:
    subprocess.run(["git", "init"], cwd=workspace, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=workspace, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.name=guarded-harness", "-c", "user.email=harness@example.invalid", "commit", "-m", "sample"],
        cwd=workspace,
        check=True,
        capture_output=True,
    )


def _eval_prompt(task_name: str) -> str:
    if task_name == "understand":
        return "Find the login logic in src/auth.py and write artifacts/login-flow.md."
    return "Fix the session expiry bug in src/auth.py, run tests, and write artifacts/fix-summary.md."


def _eval_script(task_name: str) -> list[dict[str, Any]]:
    if task_name == "understand":
        return [
            {"tool": "read_directory", "args": {"path": "src"}},
            {"tool": "read_file", "args": {"path": "src/auth.py"}},
            {
                "tool": "write_file",
                "args": {
                    "path": "artifacts/login-flow.md",
                    "content": "# Login Flow\n\n`src/auth.py` validates a `UserSession` by comparing its expiry timestamp.\n",
                },
            },
            {"tool": "final_answer", "args": {"answer": "Login flow documented."}},
        ]
    return [
        {"tool": "read_file", "args": {"path": "src/auth.py"}},
        {
            "tool": "write_file",
            "args": {
                "path": "src/auth.py",
                "content": (
                    "from __future__ import annotations\n\n"
                    "from dataclasses import dataclass\n"
                    "from datetime import datetime\n\n\n"
                    "@dataclass\n"
                    "class UserSession:\n"
                    "    user_id: str\n"
                    "    expires_at: datetime\n\n\n"
                    "def session_is_valid(session: UserSession, now: datetime | None = None) -> bool:\n"
                    "    current = now or datetime.now()\n"
                    "    return session.expires_at >= current\n"
                ),
            },
        },
        {"tool": "run_test", "args": {}},
        {"tool": "git_diff", "args": {}},
        {
            "tool": "write_file",
            "args": {
                "path": "artifacts/fix-summary.md",
                "content": "# Fix Summary\n\nChanged session validity to compare exact timestamps, then reran tests.\n",
            },
        },
        {"tool": "final_answer", "args": {"answer": "Tests pass and the fix is documented."}},
    ]


def _default_task_for_runs(runs_root: Path, run_id: str, config_file: str | None = None) -> TaskConfig:
    from .state_store import StateStore

    state = StateStore(runs_root).load(run_id)
    return load_task_config(state.task_name, config_file)


def har_path_from_runs(runs_root: Path, run_id: str) -> Path:
    from .state_store import StateStore

    return Path(StateStore(runs_root).load(run_id).workspace)


def _exit_for_result(result: HarnessResult) -> int:
    if result.status is RunStatus.COMPLETED:
        return 0
    if result.status in {RunStatus.WAITING_APPROVAL, RunStatus.WAITING_RECOVERY}:
        return 2
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
