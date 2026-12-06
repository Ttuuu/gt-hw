from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .state_store import StateStore
from .types import RunState, TaskConfig


@dataclass(slots=True)
class CompletionResult:
    ok: bool
    missing: list[str] = field(default_factory=list)
    checks: dict[str, Any] = field(default_factory=dict)


class CompletionGate:
    def __init__(self, store: StateStore):
        self.store = store

    def verify(self, state: RunState, task: TaskConfig) -> CompletionResult:
        workspace = Path(state.workspace).resolve()
        missing: list[str] = []
        checks: dict[str, Any] = {}

        for deliverable in task.deliverables:
            path = (workspace / deliverable).resolve()
            exists = path.is_file() and path.stat().st_size > 0
            checks[f"deliverable:{deliverable}"] = exists
            if not exists:
                missing.append(f"deliverable exists and is non-empty: {deliverable}")

        if task.completion_mode == "understand":
            for evidence in state.evidence:
                if evidence.get("kind") != "source_ref":
                    continue
                path = (workspace / evidence.get("path", "")).resolve()
                if not path.is_file():
                    missing.append(f"source reference exists: {evidence.get('path')}")
                    checks[f"source_ref:{evidence.get('path')}"] = False
                else:
                    checks[f"source_ref:{evidence.get('path')}"] = True

        if task.completion_mode == "fix_tests":
            current_version = state.workspace_version
            test_evidence = [
                item for item in state.evidence if item.get("kind") == "test" and item.get("exit_code") == 0
            ]
            fresh_tests = [item for item in test_evidence if item.get("workspace_version") == current_version]
            checks["fresh_test_evidence"] = bool(fresh_tests)
            if not fresh_tests:
                missing.append("successful test evidence matches current workspace version")

            diff_evidence = [item for item in state.evidence if item.get("kind") == "git_diff"]
            checks["git_diff_evidence"] = bool(diff_evidence)
            if task.require_git_diff and not diff_evidence:
                missing.append("git_diff evidence exists")

        if state.pending_approval:
            missing.append("no pending approval")
            checks["pending_approval"] = False
        else:
            checks["pending_approval"] = True

        unknown = [
            transaction
            for transaction in state.transactions.values()
            if transaction.get("status") == "started"
        ]
        checks["unknown_results"] = len(unknown)
        if unknown:
            missing.append("no UNKNOWN_RESULT transactions")

        if state.budget.tool_calls_used > state.budget.max_tool_calls:
            missing.append("tool-call budget not exceeded")
            checks["tool_budget"] = False
        else:
            checks["tool_budget"] = True

        return CompletionResult(ok=not missing, missing=missing, checks=checks)
