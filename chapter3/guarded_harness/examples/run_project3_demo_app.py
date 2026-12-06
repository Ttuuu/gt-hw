#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path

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


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Run project3 bug-fix demo through Guarded Harness")
    p.add_argument("--demo-app", required=True, help="Path to samples/2_bug_fix/demo-app")
    p.add_argument("--runs-root", required=True)
    p.add_argument("--model", choices=["fake", "openai"], default="fake")
    p.add_argument("--write-policy", choices=["deny", "approval", "direct"], default="direct")
    p.add_argument("--auto-approve", action="store_true")
    return p


def model_for_fake() -> ScriptedModel:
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


def main() -> int:
    args = parser().parse_args()
    demo_app = Path(args.demo_app).resolve()
    task = load_task_config("fix_tests", Path(__file__).resolve().parents[1] / "config" / "project3_demo_app.yaml")
    request = UserRequest(
        instruction="修复 session-policy.ts 中会话过期只比较日期的问题，运行 npm test 并写修复摘要。",
        logs=[
            "baseline: tests 7, pass 4, fail 3",
            "到期时刻视为已过期: actual false, expected true",
            "到期后立即失效: actual false, expected true",
            "会话在过期时刻之后立即失效: actual false, expected true",
        ],
        actual_errors=["AssertionError: false !== true"],
        reproduction_steps=["npm ci", "npm test --"],
        write_policy=args.write_policy,
        allowed_write=("src/auth/session-policy.ts", "artifacts/fix-summary.md"),
    )
    harness = GuardedHarness(
        workspace=demo_app,
        task_config=task,
        model=model_for_fake() if args.model == "fake" else build_model("openai"),
        tools=build_tools(demo_app, task),
        runs_root=Path(args.runs_root).resolve(),
    )
    result = harness.run_request(request)
    while args.auto_approve and result.status is RunStatus.WAITING_APPROVAL and result.approval_id:
        harness.approve(result.run_id, result.approval_id, actor="demo-runner")
        result = harness.resume(result.run_id)
    print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2, default=str))
    return 0 if result.status is RunStatus.COMPLETED else 2


if __name__ == "__main__":
    raise SystemExit(main())
