#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from guarded_harness import GuardedHarness
from guarded_harness.config import load_task_config
from guarded_harness.model import ScriptedModel, build_model
from guarded_harness.tools import build_tools
from guarded_harness.types import RunStatus, UserRequest

FIXED_POLICY = '''export interface ExpiringSession {
  expiresAt: string;
}

export function isSessionExpired(session: ExpiringSession, now: Date): boolean {
  return new Date(session.expiresAt).getTime() <= now.getTime();
}
'''

SUMMARY = """# Session Boundary Fix

- Replaced date-only string comparison with full timestamp comparison.
- Verification: `npm test --`.
- Existing tests were not modified.
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate real execution, audit and recovery evidence")
    parser.add_argument("--demo-app", required=True, help="project3 samples/2_bug_fix/demo-app")
    parser.add_argument("--node-modules", help="node_modules directory to symlink into the temporary workspace")
    parser.add_argument("--out-dir", default="artifacts/real-evidence")
    parser.add_argument("--model", choices=["openai", "fake"], default="openai")
    parser.add_argument("--auto-approve", action="store_true", help="approve pauses automatically for evidence generation")
    return parser


def capture(argv: list[str], cwd: Path, log_path: Path) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(argv, cwd=cwd, text=True, capture_output=True)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(
        f"$ {' '.join(argv)}\nexit_code={result.returncode}\n\n"
        f"--- stdout ---\n{result.stdout}\n--- stderr ---\n{result.stderr}\n",
        encoding="utf-8",
    )
    return result


def prepare_workspace(demo_app: Path, node_modules: Path | None, root: Path) -> Path:
    workspace = root / "workspace"
    shutil.copytree(
        demo_app,
        workspace,
        ignore=shutil.ignore_patterns("node_modules", "dist", "artifacts", ".git"),
    )
    if node_modules is not None:
        os.symlink(node_modules, workspace / "node_modules", target_is_directory=True)
    else:
        raise SystemExit("--node-modules is required for this demo; point it at project3/v2/node_modules")

    subprocess.run(["git", "init", "-q"], cwd=workspace, check=True)
    subprocess.run(["git", "add", "."], cwd=workspace, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=guarded-harness",
            "-c",
            "user.email=harness@example.invalid",
            "commit",
            "-qm",
            "baseline",
        ],
        cwd=workspace,
        check=True,
    )
    return workspace


def fake_model() -> ScriptedModel:
    return ScriptedModel(
        [
            {"tool": "run_test", "args": {}},
            {"tool": "read_file", "args": {"path": "tests/session-boundary.test.ts"}},
            {"tool": "read_file", "args": {"path": "src/auth/session-policy.ts"}},
            {"tool": "write_file", "args": {"path": "src/auth/session-policy.ts", "content": FIXED_POLICY}},
            {"tool": "run_test", "args": {}},
            {"tool": "git_diff", "args": {"path": "src/auth/session-policy.ts"}},
            {"tool": "write_file", "args": {"path": "artifacts/fix-summary.md", "content": SUMMARY}},
            {"tool": "final_answer", "args": {"answer": "session expiry boundary fixed; npm test passes"}},
        ]
    )


def build_request(baseline_text: str) -> UserRequest:
    error_lines = [
        line.strip()
        for line in baseline_text.splitlines()
        if "false !== true" in line or "AssertionError" in line
    ]
    return UserRequest(
        instruction="修复 session-policy.ts 中会话过期只比较日期的问题，运行 npm test 并写修复摘要。",
        logs=[baseline_text[-8000:]],
        actual_errors=error_lines[:20] or ["baseline test failed"],
        reproduction_steps=["npm ci", "npm test --"],
        write_policy="approval",
        allowed_write=("src/auth/session-policy.ts", "artifacts/fix-summary.md"),
    )


def main() -> int:
    args = build_parser().parse_args()
    demo_app = Path(args.demo_app).resolve()
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    provider = build_model(args.model) if args.model == "openai" else fake_model()
    node_modules = Path(args.node_modules).resolve() if args.node_modules else None
    task = load_task_config("fix_tests", Path(__file__).resolve().parents[1] / "config" / "project3_demo_app.yaml")

    tmp = Path(tempfile.mkdtemp(prefix="guarded-evidence-"))
    workspace = prepare_workspace(demo_app, node_modules, tmp)
    baseline = capture(["npm", "test", "--"], workspace, out_dir / "baseline.log")
    if baseline.returncode == 0:
        raise SystemExit("baseline unexpectedly passed; expected 7 tests / 4 pass / 3 fail")

    request = build_request((out_dir / "baseline.log").read_text(encoding="utf-8"))
    harness = GuardedHarness(
        workspace=workspace,
        task_config=task,
        model=provider,
        tools=build_tools(workspace, task),
        runs_root=tmp / "runs",
    )
    result = harness.run_request(request)
    pauses: list[dict[str, Any]] = []
    approvals: list[dict[str, Any]] = []
    while result.status is RunStatus.WAITING_APPROVAL and args.auto_approve and result.approval_id:
        pauses.append(result.to_dict())
        approval = harness.approve(result.run_id, result.approval_id, actor="evidence-generator")
        approvals.append(approval)
        result = harness.resume(result.run_id)

    if result.status is not RunStatus.COMPLETED:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        return 2

    post = capture(["npm", "test", "--"], workspace, out_dir / "post-fix.log")
    run_dir = harness.store.run_dir(result.run_id)
    shutil.copytree(run_dir, out_dir / "run", dirs_exist_ok=True)
    (out_dir / "result.json").write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "pauses.json").write_text(json.dumps(pauses, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "approvals.json").write_text(json.dumps(approvals, ensure_ascii=False, indent=2), encoding="utf-8")
    shutil.copy2(workspace / "artifacts" / "fix-summary.md", out_dir / "fix-summary.md")
    shutil.copy2(workspace / "src" / "auth" / "session-policy.ts", out_dir / "session-policy.fixed.ts")

    state = json.loads((out_dir / "run" / "state.json").read_text(encoding="utf-8"))
    audit_lines = (out_dir / "run" / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    audit_summary = f"""# Audit Record

- Events: {len(audit_lines)}
- Source: `run/audit.jsonl`
- Run ID: `{result.run_id}`

The append-only audit contains Gate decisions, approvals, execution start/result,
test evidence, write evidence, git_diff evidence and CompletionGate output.
"""
    (out_dir / "audit-record.md").write_text(audit_summary, encoding="utf-8")
    shutil.copy2(out_dir / "run" / "audit.jsonl", out_dir / "audit-record.jsonl")

    run_record = f"""# Complete Run Record

- Run ID: `{result.run_id}`
- Status: `{result.status.value}`
- Model: `{args.model}`
- Baseline exit code: `{baseline.returncode}`
- Post-fix exit code: `{post.returncode}`
- Workspace: `{workspace}`
- State: `run/state.json`
- Audit: `run/audit.jsonl`
- Checkpoints: `run/checkpoints/`

## Baseline

See `baseline.log`.

## Post-fix

See `post-fix.log`.

## State Snapshot

```json
{json.dumps({k: state[k] for k in ("run_id", "status", "stop_reason", "workspace_version", "budget") if k in state}, ensure_ascii=False, indent=2)}
```
"""
    (out_dir / "run-record.md").write_text(run_record, encoding="utf-8")

    if pauses:
        checkpoint_files = sorted((out_dir / "run" / "checkpoints").glob("step-*.json"))
        recovery = f"""# Checkpoint Recovery Record

- Run ID: `{result.run_id}`
- Paused status: `{pauses[0]['status']}`
- Approval ID: `{pauses[0]['approval_id']}`
- Final status: `{result.status.value}`
- Checkpoints: {', '.join(f'`{path.name}`' for path in checkpoint_files)}

The run paused for approval, persisted the pending Tool Call and Checkpoint,
then resumed after approval. The resume path verified the Checkpoint, approval
and workspace version before executing the pending write.

Pauses: `pauses.json`
Approvals: `approvals.json`
Audit: `run/audit.jsonl`
"""
        (out_dir / "recovery-record.md").write_text(recovery, encoding="utf-8")
    else:
        (out_dir / "recovery-record.md").write_text(
            "# Checkpoint Recovery Record\n\nNo approval pause occurred. "
            "Run with `--auto-approve` or use policy `approval` to generate a pause/resume record.\n",
            encoding="utf-8",
        )

    summary = {
        "out_dir": str(out_dir),
        "run_id": result.run_id,
        "status": result.status.value,
        "model": args.model,
        "baseline_exit": baseline.returncode,
        "post_fix_exit": post.returncode,
        "pauses": len(pauses),
        "audit_events": len(audit_lines),
        "checkpoints": len(list((out_dir / "run" / "checkpoints").glob("step-*.json"))),
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if post.returncode == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
