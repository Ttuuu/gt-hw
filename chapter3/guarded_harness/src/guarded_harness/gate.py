from __future__ import annotations

from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

from .audit import AuditLog
from .sandbox import Sandbox, SandboxViolation
from .state_store import ApprovalStore, StateStore, fingerprint
from .tools import HarnessTool
from .types import GateDecision, GateDecisionType, RunState, TaskConfig


class Gate:
    """Single admission point for all model-proposed tool calls."""

    def __init__(
        self,
        *,
        sandbox: Sandbox,
        task: TaskConfig,
        store: StateStore,
        approvals: ApprovalStore,
        audit: AuditLog,
    ):
        self.sandbox = sandbox
        self.task = task
        self.store = store
        self.approvals = approvals
        self.audit = audit

    def evaluate(
        self,
        state: RunState,
        tool: HarnessTool,
        arguments: dict[str, Any],
        *,
        tool_call_id: str,
        step: int,
    ) -> GateDecision:
        call_fingerprint = fingerprint(tool.name, arguments)
        if tool.repeatable:
            call_fingerprint = fingerprint(
                tool.name,
                {"arguments": arguments, "workspace_version": state.workspace_version},
            )
        if not isinstance(arguments, dict):
            return self._deny(state, tool, tool_call_id, call_fingerprint, step, "INVALID_ARGUMENT", "arguments must be an object")

        try:
            Draft202012Validator(tool.input_schema).validate(arguments)
        except ValidationError as exc:
            field = ".".join(str(part) for part in exc.path) or "<root>"
            return self._deny(
                state,
                tool,
                tool_call_id,
                call_fingerprint,
                step,
                "INVALID_ARGUMENT",
                f"{field}: {exc.message}",
            )

        try:
            self.sandbox.preflight_tool(tool.name, arguments)
        except SandboxViolation as exc:
            return self._deny(state, tool, tool_call_id, call_fingerprint, step, "SANDBOX_DENIED", str(exc))

        if state.budget.tool_calls_used >= state.budget.max_tool_calls:
            return self._deny(state, tool, tool_call_id, call_fingerprint, step, "BUDGET_EXHAUSTED", "tool call budget exhausted")

        if state.attempt_counts.get(call_fingerprint, 0) >= 2:
            return self._deny(state, tool, tool_call_id, call_fingerprint, step, "DUPLICATE_CALL", "same call was already attempted twice")

        is_mutating = tool.mutating
        requires_approval = self.task.approval_required and (tool.requires_approval or tool.name in self.task.approval_tools)
        if is_mutating and call_fingerprint in state.successful_fingerprints:
            return self._deny(
                state,
                tool,
                tool_call_id,
                call_fingerprint,
                step,
                "ALREADY_APPLIED",
                "this mutating call already completed successfully",
            )

        if requires_approval:
            approval = self._existing_approval(state, call_fingerprint)
            if approval is not None:
                status = approval.get("status")
                if approval.get("workspace_version") != state.workspace_version:
                    return self._deny(
                        state,
                        tool,
                        tool_call_id,
                        call_fingerprint,
                        step,
                        "STALE_APPROVAL",
                        "workspace changed after approval was requested",
                    )
                if status == "approved" and self.approvals.is_valid(approval, workspace_version=state.workspace_version):
                    return self._allow(
                        state,
                        tool,
                        tool_call_id,
                        call_fingerprint,
                        step,
                        approval_id=approval["approval_id"],
                    )
                if status == "rejected":
                    return self._deny(
                        state,
                        tool,
                        tool_call_id,
                        call_fingerprint,
                        step,
                        "APPROVAL_REJECTED",
                        "the requested action was rejected",
                    )
                if status == "pending":
                    return self._require_approval(
                        state,
                        tool,
                        tool_call_id,
                        call_fingerprint,
                        step,
                        approval["approval_id"],
                    )

            request = self.approvals.create(
                state,
                tool_call_id=tool_call_id,
                tool_name=tool.name,
                arguments=arguments,
                call_fingerprint=call_fingerprint,
                step=step,
                ttl_seconds=self.task.approval_ttl_seconds,
            )
            self.audit.append(
                "approval_requested",
                run_id=state.run_id,
                step=step,
                tool_call_id=tool_call_id,
                tool=tool.name,
                approval_id=request["approval_id"],
                args_hash=request["args_hash"],
                actor="policy",
            )
            return self._require_approval(
                state,
                tool,
                tool_call_id,
                call_fingerprint,
                step,
                request["approval_id"],
            )

        return self._allow(state, tool, tool_call_id, call_fingerprint, step)

    def _existing_approval(self, state: RunState, call_fingerprint: str) -> dict[str, Any] | None:
        if state.pending_approval and state.pending_approval.get("fingerprint") == call_fingerprint:
            try:
                return self.approvals.load(state.run_id, state.pending_approval["approval_id"])
            except FileNotFoundError:
                pass
        for approval in self.approvals.find_pending(state.run_id):
            if approval.get("fingerprint") == call_fingerprint:
                return approval
        directory = self.approvals.approvals_dir(state.run_id)
        if directory.exists():
            for path in sorted(directory.glob("appr-*.json")):
                approval = self.approvals.load(state.run_id, path.stem)
                if approval.get("fingerprint") == call_fingerprint:
                    return approval
        return None

    def _allow(
        self,
        state: RunState,
        tool: HarnessTool,
        tool_call_id: str,
        call_fingerprint: str,
        step: int,
        *,
        approval_id: str | None = None,
    ) -> GateDecision:
        decision = GateDecision(
            decision=GateDecisionType.ALLOW,
            rule="allow",
            reason="call passed admission checks",
            fingerprint=call_fingerprint,
            approval_id=approval_id,
        )
        self.audit.append(
            "gate",
            run_id=state.run_id,
            step=step,
            tool_call_id=tool_call_id,
            tool=tool.name,
            decision=decision.decision.value,
            rule=decision.rule,
            actor="policy",
        )
        return decision

    def _deny(
        self,
        state: RunState,
        tool: HarnessTool,
        tool_call_id: str,
        call_fingerprint: str,
        step: int,
        error_code: str,
        reason: str,
    ) -> GateDecision:
        decision = GateDecision(
            decision=GateDecisionType.DENY,
            rule=error_code.lower(),
            reason=reason,
            fingerprint=call_fingerprint,
            error_code=error_code,
        )
        self.audit.append(
            "gate",
            run_id=state.run_id,
            step=step,
            tool_call_id=tool_call_id,
            tool=tool.name,
            decision=decision.decision.value,
            rule=decision.rule,
            reason=reason,
            actor="policy",
        )
        return decision

    def _require_approval(
        self,
        state: RunState,
        tool: HarnessTool,
        tool_call_id: str,
        call_fingerprint: str,
        step: int,
        approval_id: str,
    ) -> GateDecision:
        decision = GateDecision(
            decision=GateDecisionType.REQUIRE_APPROVAL,
            rule="approval_required",
            reason="call requires a human approval",
            fingerprint=call_fingerprint,
            approval_id=approval_id,
        )
        self.audit.append(
            "gate",
            run_id=state.run_id,
            step=step,
            tool_call_id=tool_call_id,
            tool=tool.name,
            decision=decision.decision.value,
            rule=decision.rule,
            approval_id=approval_id,
            actor="policy",
        )
        return decision
