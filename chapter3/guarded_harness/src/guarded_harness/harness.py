from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any, Generator, Iterable

from smolagents.agents import ActionOutput, ToolCallingAgent, ToolOutput
from smolagents.memory import ActionStep, TaskStep, ToolCall
from smolagents.models import ChatMessage, MessageRole
from smolagents.monitoring import Timing

from .audit import AuditLog
from .checkpoint import CheckpointStore
from .completion import CompletionGate
from .config import apply_user_request
from .gate import Gate
from .model import build_model
from .sandbox import Sandbox, SandboxViolation
from .state_store import ApprovalStore, StateStore, fingerprint, run_lock, workspace_version
from .tools import HarnessTool, bind_tools, build_tools
from .types import (
    Budget,
    GateDecision,
    GateDecisionType,
    HarnessResult,
    RunState,
    RunStatus,
    StopReason,
    TaskConfig,
    ToolOutcome,
    UserRequest,
)


class HarnessPaused(BaseException):
    def __init__(self, status: RunStatus, message: str, *, approval_id: str | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.approval_id = approval_id


class GuardedToolCallingAgent(ToolCallingAgent):
    def __init__(
        self,
        *,
        tools,
        model,
        task: TaskConfig,
        state: RunState,
        store: StateStore,
        approvals: ApprovalStore,
        audit: AuditLog,
        checkpoints: CheckpointStore,
        gate: Gate,
        completion: CompletionGate,
        **kwargs,
    ):
        super().__init__(tools=tools, model=model, **kwargs)
        self.task_config = task
        self.run_state = state
        self.store = store
        self.approvals = approvals
        self.audit = audit
        self.checkpoints = checkpoints
        self.gate = gate
        self.completion = completion
        self._decisions: dict[str, GateDecision] = {}

    def process_tool_calls(self, chat_message: ChatMessage, memory_step: ActionStep) -> Generator[ToolCall | ToolOutput, None, None]:
        calls = [
            ToolCall(
                name=tool_call.function.name,
                arguments=tool_call.function.arguments or {},
                id=tool_call.id,
            )
            for tool_call in (chat_message.tool_calls or [])
        ]
        preflight = self._preflight_calls(calls, memory_step)
        approval_ids = [decision.approval_id for decision in preflight.values() if decision.approval_id]
        if any(decision.needs_approval for decision in preflight.values()):
            self._pause_for_approval(calls, chat_message, memory_step, approval_ids)

        for call in calls:
            yield call
            outcome = self._execute_call(call, memory_step, preflight.get(call.id))
            observation = json.dumps(
                {
                    "ok": outcome.ok,
                    "output": outcome.output,
                    "error_code": outcome.error_code,
                    "error_message": outcome.error_message,
                },
                ensure_ascii=False,
                default=str,
            )
            memory_step.observations = (memory_step.observations or "") + observation + "\n"
            memory_step.tool_calls = calls
            memory_step.action_output = outcome.output
            yield ToolOutput(
                id=call.id,
                output=outcome.output,
                is_final_answer=outcome.is_final_answer,
                observation=observation,
                tool_call=call,
            )

    def resume_pending_batch(self) -> tuple[ActionOutput, ActionStep]:
        pending = self.run_state.pending_batch
        if not pending:
            return ActionOutput(output=None, is_final_answer=False), ActionStep(
                step_number=self.run_state.step + 1, timing=Timing(start_time=time.time())
            )
        chat_message = ChatMessage.from_dict(pending["model_output_message"])
        memory_step = ActionStep(
            step_number=int(pending["step_number"]),
            timing=Timing(start_time=time.time()),
            model_output_message=chat_message,
            model_output=pending.get("model_output"),
        )
        self.run_state.status = RunStatus.RUNNING
        self.run_state.pending_batch = None
        self.run_state.pending_approval = None
        final_answer = None
        got_final = False
        for output in self.process_tool_calls(chat_message, memory_step):
            if isinstance(output, ToolOutput) and output.is_final_answer:
                final_answer = output.output
                got_final = True
        return ActionOutput(output=final_answer, is_final_answer=got_final), memory_step

    def _preflight_calls(self, calls: list[ToolCall], memory_step: ActionStep) -> dict[str, GateDecision]:
        decisions: dict[str, GateDecision] = {}
        for call in calls:
            if call.name == "final_answer":
                continue
            tool = self.tools.get(call.name)
            if not isinstance(tool, HarnessTool):
                decisions[call.id] = GateDecision(
                    decision=GateDecisionType.DENY,
                    rule="unknown_tool",
                    reason=f"Unknown or non-guarded tool: {call.name}",
                    fingerprint=fingerprint(call.name, call.arguments or {}),
                    error_code="UNKNOWN_TOOL",
                )
                continue
            decisions[call.id] = self.gate.evaluate(
                self.run_state,
                tool,
                call.arguments or {},
                tool_call_id=call.id,
                step=memory_step.step_number,
            )
        self._decisions = decisions
        return decisions

    def _pause_for_approval(
        self,
        calls: list[ToolCall],
        chat_message: ChatMessage,
        memory_step: ActionStep,
        approval_ids: list[str],
    ) -> None:
        requests = [self.approvals.load(self.run_state.run_id, approval_id) for approval_id in approval_ids]
        self.run_state.status = RunStatus.WAITING_APPROVAL
        self.run_state.budget.pause_clock()
        self.run_state.pending_batch = {
            "step_number": memory_step.step_number,
            "model_output": memory_step.model_output,
            "model_output_message": chat_message.dict(),
            "tool_calls": [
                {"id": call.id, "name": call.name, "arguments": call.arguments} for call in calls
            ],
            "approval_ids": approval_ids,
        }
        self.run_state.pending_approval = requests[0] if requests else None
        self.store.save(self.run_state)
        self.checkpoints.save(self.run_state, self.run_state.history)
        self.audit.append(
            "run_paused",
            run_id=self.run_state.run_id,
            step=memory_step.step_number,
            reason="WAITING_APPROVAL",
            approval_ids=approval_ids,
        )
        raise HarnessPaused(RunStatus.WAITING_APPROVAL, "waiting for approval", approval_id=approval_ids[0] if approval_ids else None)

    def _execute_call(
        self,
        call: ToolCall,
        memory_step: ActionStep,
        decision: GateDecision | None,
    ) -> ToolOutcome:
        if call.name == "final_answer":
            return self._complete(call)
        if decision is None:
            tool = self.tools.get(call.name)
            if not isinstance(tool, HarnessTool):
                return ToolOutcome(False, None, "", error_code="UNKNOWN_TOOL", error_message=f"Unknown tool {call.name}")
            decision = self.gate.evaluate(
                self.run_state,
                tool,
                call.arguments or {},
                tool_call_id=call.id,
                step=memory_step.step_number,
            )
        if decision.decision is GateDecisionType.DENY:
            self.audit.append(
                "tool_blocked",
                run_id=self.run_state.run_id,
                step=memory_step.step_number,
                tool_call_id=call.id,
                tool=call.name,
                error_code=decision.error_code,
                reason=decision.reason,
                actor="policy",
            )
            return ToolOutcome(
                False,
                None,
                "",
                started=False,
                error_code=decision.error_code or "DENIED",
                error_message=decision.reason,
            )

        tool = self.tools.get(call.name)
        if not isinstance(tool, HarnessTool):
            return ToolOutcome(False, None, "", error_code="UNKNOWN_TOOL", error_message=f"Unknown tool {call.name}")
        self.store.record_call_started(
            self.run_state,
            decision.fingerprint,
            call.id,
            tool_name=call.name,
            arguments=call.arguments,
        )
        self.audit.append(
            "execution_started",
            run_id=self.run_state.run_id,
            step=memory_step.step_number,
            tool_call_id=call.id,
            tool=call.name,
            approval_id=decision.approval_id,
            actor="policy",
        )
        started = time.monotonic()
        try:
            result = tool(**(call.arguments or {}), sanitize_inputs_outputs=True)
        except Exception as exc:
            error = {"type": type(exc).__name__, "message": str(exc)}
            self.store.record_call_failed(self.run_state, decision.fingerprint, call.id, error)
            self.audit.append(
                "execution",
                run_id=self.run_state.run_id,
                step=memory_step.step_number,
                tool_call_id=call.id,
                tool=call.name,
                result_code="error",
                duration_ms=int((time.monotonic() - started) * 1000),
                error=error,
            )
            return ToolOutcome(False, None, "", started=True, error_code="EXECUTION_ERROR", error_message=str(exc))
        try:
            self.store.record_call_finished(self.run_state, decision.fingerprint, call.id, result)
        except Exception as exc:
            self.run_state.status = RunStatus.WAITING_RECOVERY
            self.run_state.stop_reason = StopReason.UNKNOWN_RESULT
            self.run_state.budget.pause_clock()
            self.store.save(self.run_state)
            self.checkpoints.save(self.run_state, self.run_state.history)
            raise HarnessPaused(RunStatus.WAITING_RECOVERY, f"result persistence failed: {exc}") from exc

        evidence = result.get("evidence") if isinstance(result, dict) else None
        if evidence:
            self.store.append_evidence(self.run_state, evidence)
        if tool.mutating:
            self.store.update_workspace_version(self.run_state)
        self.audit.append(
            "execution",
            run_id=self.run_state.run_id,
            step=memory_step.step_number,
            tool_call_id=call.id,
            tool=call.name,
            result_code="ok" if not (isinstance(result, dict) and result.get("ok") is False) else "error",
            duration_ms=int((time.monotonic() - started) * 1000),
            evidence=evidence,
        )
        return ToolOutcome(
            True if not isinstance(result, dict) or result.get("ok", True) else False,
            result,
            "",
            started=True,
            evidence=evidence,
        )

    def _complete(self, call: ToolCall) -> ToolOutcome:
        answer = (call.arguments or {}).get("answer")
        result = self.completion.verify(self.run_state, self.task_config)
        self.audit.append(
            "completion_check",
            run_id=self.run_state.run_id,
            step=self.run_state.step,
            tool_call_id=call.id,
            ok=result.ok,
            missing=result.missing,
        )
        if not result.ok:
            return ToolOutcome(
                False,
                {"ok": False, "error": {"code": "COMPLETION_REJECTED", "missing": result.missing}, "execution": {"started": False}},
                "",
                started=False,
                error_code="COMPLETION_REJECTED",
                error_message="; ".join(result.missing),
                is_final_answer=False,
            )
        self.run_state.checks = result.checks
        return ToolOutcome(True, answer, "", started=False, is_final_answer=True)


class GuardedHarness:
    def __init__(
        self,
        *,
        workspace: str | Path,
        task_config: TaskConfig,
        model=None,
        tools: Iterable[HarnessTool] | None = None,
        runs_root: str | Path | None = None,
        run_id: str | None = None,
    ):
        self.workspace = Path(workspace).resolve()
        self.task_config = task_config
        self.model = model
        self.tools = list(tools) if tools is not None else build_tools(self.workspace, task_config)
        self.runs_root = Path(runs_root) if runs_root is not None else Path.cwd() / "runs"
        self.store = StateStore(self.runs_root)
        self.approvals = ApprovalStore(self.runs_root)
        self.run_id = run_id

    def run(self, task: str, request: UserRequest | None = None) -> HarnessResult:
        effective_task = apply_user_request(self.task_config, request) if request is not None else self.task_config
        prompt = request.render_prompt() if request is not None else task
        budget = Budget(
            max_steps=effective_task.max_steps,
            max_tool_calls=effective_task.max_tool_calls,
            max_tokens=effective_task.max_tokens,
            max_seconds=effective_task.max_seconds,
        )
        state = self.store.create_run(
            effective_task.name,
            prompt,
            self.workspace,
            budget,
            run_id=self.run_id,
            task_config=effective_task.to_dict(),
            user_request=request.to_dict() if request is not None else {},
        )
        self.run_id = state.run_id
        with run_lock(self.store.run_dir(state.run_id)):
            audit = AuditLog(self.store.run_dir(state.run_id) / "audit.jsonl")
            audit.append(
                "run_started",
                run_id=state.run_id,
                task_name=state.task_name,
                workspace=state.workspace,
                write_policy=request.write_policy if request is not None else "task_config",
                allowed_write=list(effective_task.allowed_write),
            )
            return self._drive(state, audit)

    def run_request(self, request: UserRequest) -> HarnessResult:
        return self.run(request.instruction, request=request)

    def resume(self, run_id: str | None = None) -> HarnessResult:
        run_id = run_id or self.run_id
        if not run_id:
            raise ValueError("run_id is required")
        state = self.store.load(run_id)
        self.run_id = run_id
        with run_lock(self.store.run_dir(run_id)):
            audit = AuditLog(self.store.run_dir(run_id) / "audit.jsonl")
            checkpoints = CheckpointStore(self.store.run_dir(run_id))
            checkpoint = checkpoints.latest(run_id)
            if checkpoint is None or not checkpoints.verify(checkpoint):
                state.status = RunStatus.WAITING_RECOVERY
                state.stop_reason = StopReason.UNKNOWN_RESULT
                state.budget.pause_clock()
                self.store.save(state)
                audit.append("checkpoint_invalid", run_id=run_id)
                return self._result(state, message="checkpoint missing, corrupt or unverifiable")
            if not state.history and checkpoint.get("memory_steps"):
                state.history = list(checkpoint["memory_steps"])
            audit.append("checkpoint_loaded", run_id=run_id, step=checkpoint.get("step"))
            if state.status in {RunStatus.COMPLETED, RunStatus.STOPPED, RunStatus.FAILED, RunStatus.CANCELLED}:
                return self._result(state)
            if self._has_unknown_result(state):
                state.status = RunStatus.WAITING_RECOVERY
                state.stop_reason = StopReason.UNKNOWN_RESULT
                state.budget.pause_clock()
                self.store.save(state)
                return self._result(state, message="unknown-result transaction requires reconciliation")
            if state.pending_batch:
                pending = state.pending_batch
                approval_ids = pending.get("approval_ids", [])
                requests = [self.approvals.load(run_id, approval_id) for approval_id in approval_ids]
                if any(request.get("status") == "pending" for request in requests):
                    return self._result(state)
                if any(request.get("status") == "rejected" for request in requests):
                    pass
                elif any(request.get("workspace_version") != workspace_version(state.workspace) for request in requests):
                    state.status = RunStatus.WAITING_RECOVERY
                    state.stop_reason = StopReason.STALE_APPROVAL
                    state.budget.pause_clock()
                    self.store.save(state)
                    return self._result(state, message="workspace changed since approval")
                state.budget.resume_clock()
                self.store.save(state)
                agent = self._build_agent(state, audit)
                try:
                    output, action_step = agent.resume_pending_batch()
                except HarnessPaused as paused:
                    return self._result(self.store.load(run_id), message=paused.message)
                self._record_step(state, agent, action_step, output)
                if output.is_final_answer:
                    state.status = RunStatus.COMPLETED
                    state.output = output.output
                    state.budget.pause_clock()
                    self.store.save(state)
                    audit.append("run_completed", run_id=state.run_id, output=output.output)
                    return self._result(state)
            state.budget.resume_clock()
            self.store.save(state)
            audit.append("run_resumed", run_id=state.run_id)
            return self._drive(state, audit)

    def approve(self, run_id: str, approval_id: str, *, actor: str, reason: str | None = None) -> dict[str, Any]:
        request = self.approvals.decide(run_id, approval_id, "approve", actor=actor, reason=reason)
        state = self.store.load(run_id)
        state.pending_approval = request
        self.store.save(state)
        audit = AuditLog(self.store.run_dir(run_id) / "audit.jsonl")
        audit.append(
            "approval",
            run_id=run_id,
            approval_id=approval_id,
            tool_call_id=request.get("tool_call_id"),
            decision="approve",
            actor=actor,
            reason=reason,
        )
        return request

    def reject(self, run_id: str, approval_id: str, *, actor: str, reason: str | None = None) -> dict[str, Any]:
        request = self.approvals.decide(run_id, approval_id, "reject", actor=actor, reason=reason)
        state = self.store.load(run_id)
        state.pending_approval = request
        self.store.save(state)
        audit = AuditLog(self.store.run_dir(run_id) / "audit.jsonl")
        audit.append(
            "approval",
            run_id=run_id,
            approval_id=approval_id,
            tool_call_id=request.get("tool_call_id"),
            decision="reject",
            actor=actor,
            reason=reason,
        )
        return request

    def status(self, run_id: str | None = None) -> RunState:
        return self.store.load(run_id or self.run_id)

    def audit_events(self, run_id: str | None = None) -> list[dict[str, Any]]:
        run_id = run_id or self.run_id
        return AuditLog(self.store.run_dir(run_id) / "audit.jsonl").read(run_id)

    def _drive(self, state: RunState, audit: AuditLog) -> HarnessResult:
        state.budget.resume_clock()
        agent = self._build_agent(state, audit)
        while state.step < state.budget.max_steps:
            if _elapsed_seconds(state) > state.budget.max_seconds:
                return self._stop(state, StopReason.BUDGET_EXHAUSTED, audit)
            if state.no_progress_streak >= 3:
                return self._stop(state, StopReason.NO_PROGRESS, audit)
            state.status = RunStatus.RUNNING
            self.store.save(state)
            action_step = ActionStep(step_number=state.step + 1, timing=Timing(start_time=time.time()))
            try:
                output = agent.step(action_step)
            except HarnessPaused as paused:
                state = self.store.load(state.run_id)
                return self._result(state, message=paused.message)
            except Exception as exc:
                state.status = RunStatus.FAILED
                state.stop_reason = StopReason.COMPLETION_UNPROVEN
                state.budget.pause_clock()
                self.store.save(state)
                audit.append("run_failed", run_id=state.run_id, error=str(exc))
                return self._result(state, message=str(exc))
            self._record_step(state, agent, action_step, output)
            if output.is_final_answer:
                state.status = RunStatus.COMPLETED
                state.output = output.output
                state.budget.pause_clock()
                self.store.save(state)
                audit.append("run_completed", run_id=state.run_id, output=output.output)
                return self._result(state)
            if not self._step_made_progress(action_step):
                state.no_progress_streak += 1
            else:
                state.no_progress_streak = 0
            self.store.save(state)
        return self._stop(state, StopReason.MAX_STEPS, audit)

    def _build_agent(self, state: RunState, audit: AuditLog) -> GuardedToolCallingAgent:
        effective_task = TaskConfig.from_dict(state.task_config) if state.task_config else self.task_config
        sandbox = Sandbox(state.workspace, effective_task)
        bind_tools(self.tools, sandbox)
        checkpoints = CheckpointStore(self.store.run_dir(state.run_id))
        gate = Gate(
            sandbox=sandbox,
            task=effective_task,
            store=self.store,
            approvals=self.approvals,
            audit=audit,
        )
        completion = CompletionGate(self.store)
        model = self.model or build_model("fake", [])
        agent = GuardedToolCallingAgent(
            tools=self.tools,
            model=model,
            task=effective_task,
            state=state,
            store=self.store,
            approvals=self.approvals,
            audit=audit,
            checkpoints=checkpoints,
            gate=gate,
            completion=completion,
            max_steps=state.budget.max_steps,
        )
        agent.memory.system_prompt = _system_prompt_step(agent)
        agent.memory.reset()
        agent.memory.steps.append(TaskStep(task=state.task))
        for item in state.history:
            agent.memory.steps.append(_history_item_to_step(item))
        agent.task = state.task
        return agent

    def _record_step(self, state: RunState, agent: GuardedToolCallingAgent, action_step: ActionStep, output: ActionOutput) -> None:
        action_step.timing.end_time = time.time()
        action_step.is_final_answer = bool(output.is_final_answer)
        action_step.action_output = output.output
        if action_step not in agent.memory.steps:
            agent.memory.steps.append(action_step)
        state.step = max(state.step, action_step.step_number)
        state.budget.steps_used = state.step
        state.history.append(_history_item_from_step(action_step))
        self.store.save(state)
        CheckpointStore(self.store.run_dir(state.run_id)).save(state, state.history)

    def _step_made_progress(self, action_step: ActionStep) -> bool:
        if action_step.observations and "error" not in action_step.observations.lower():
            return True
        return bool(action_step.action_output is not None and action_step.is_final_answer)

    def _stop(self, state: RunState, reason: StopReason, audit: AuditLog) -> HarnessResult:
        state.status = RunStatus.STOPPED
        state.stop_reason = reason
        state.budget.pause_clock()
        self.store.save(state)
        CheckpointStore(self.store.run_dir(state.run_id)).save(state, state.history)
        audit.append("run_stopped", run_id=state.run_id, stop_reason=reason.value)
        return self._result(state)

    def _result(self, state: RunState, message: str | None = None) -> HarnessResult:
        pending = self.approvals.find_pending(state.run_id)
        approval_id = pending[0]["approval_id"] if pending else (state.pending_approval or {}).get("approval_id")
        return HarnessResult(
            run_id=state.run_id,
            status=state.status,
            stop_reason=state.stop_reason,
            output=state.output,
            approval_id=approval_id,
            message=message,
            state_path=str(self.store.state_path(state.run_id)),
        )

    def _has_unknown_result(self, state: RunState) -> bool:
        return any(transaction.get("status") == "started" for transaction in state.transactions.values())


def _system_prompt_step(agent: ToolCallingAgent):
    from smolagents.memory import SystemPromptStep

    return SystemPromptStep(system_prompt=agent.system_prompt)


def _history_item_from_step(step: ActionStep) -> dict[str, Any]:
    return {
        "kind": "ActionStep",
        "step_number": step.step_number,
        "model_output": step.model_output,
        "tool_calls": [
            {"name": call.name, "arguments": call.arguments, "id": call.id}
            for call in (step.tool_calls or [])
        ],
        "observations": step.observations,
        "action_output": step.action_output,
        "is_final_answer": step.is_final_answer,
    }


def _history_item_to_step(item: dict[str, Any]) -> ActionStep:
    if item.get("kind") == "TaskStep":
        return TaskStep(task=item.get("task", ""))
    return ActionStep(
        step_number=int(item.get("step_number", 1)),
        timing=Timing(start_time=0.0, end_time=0.0),
        model_output=item.get("model_output"),
        tool_calls=[
            ToolCall(name=call["name"], arguments=call.get("arguments", {}), id=call.get("id", "call"))
            for call in item.get("tool_calls", [])
        ],
        observations=item.get("observations"),
        action_output=item.get("action_output"),
        is_final_answer=bool(item.get("is_final_answer")),
    )


def _elapsed_seconds(state: RunState) -> float:
    return state.budget.elapsed_seconds()
