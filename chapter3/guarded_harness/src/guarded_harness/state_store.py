from __future__ import annotations

import hashlib
import json
import os
import tempfile
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

from .types import Budget, RunState, RunStatus, StopReason, TaskConfig, utc_now


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def fingerprint(tool_name: str, arguments: dict[str, Any]) -> str:
    return sha256_text(canonical_json({"tool": tool_name, "arguments": arguments}))


def workspace_version(workspace: str | Path) -> str:
    root = Path(workspace).resolve()
    digest = hashlib.sha256()
    ignored = {".git", "node_modules", "dist", "build", ".venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "artifacts"}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part in ignored for part in relative.parts):
            continue
        if path.is_dir():
            digest.update(b"D")
            digest.update(relative.as_posix().encode("utf-8"))
            continue
        digest.update(b"F")
        digest.update(relative.as_posix().encode("utf-8"))
        try:
            digest.update(path.read_bytes())
        except OSError:
            digest.update(b"<unreadable>")
    return digest.hexdigest()


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True, default=str)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, path)
    finally:
        if temp_path.exists():
            temp_path.unlink(missing_ok=True)


class StateStore:
    def __init__(self, runs_root: str | Path):
        self.runs_root = Path(runs_root).resolve()
        self.runs_root.mkdir(parents=True, exist_ok=True)

    def create_run(
        self,
        task_name: str,
        task: str,
        workspace: str | Path,
        budget: Budget,
        *,
        run_id: str | None = None,
        task_config: dict[str, Any] | None = None,
        user_request: dict[str, Any] | None = None,
    ) -> RunState:
        run_id = run_id or f"run-{uuid.uuid4().hex[:12]}"
        workspace_path = Path(workspace).resolve()
        state = RunState(
            run_id=run_id,
            task_name=task_name,
            task=task,
            workspace=str(workspace_path),
            status=RunStatus.RUNNING,
            budget=budget,
            workspace_version=workspace_version(workspace_path),
            task_config=task_config or {},
            user_request=user_request or {},
        )
        self.run_dir(run_id).mkdir(parents=True, exist_ok=True)
        self.run_dir(run_id, "checkpoints").mkdir(exist_ok=True)
        self.run_dir(run_id, "approvals").mkdir(exist_ok=True)
        self.run_dir(run_id, "artifacts").mkdir(exist_ok=True)
        self.save(state)
        return state

    def run_dir(self, run_id: str, *parts: str) -> Path:
        return self.runs_root.joinpath(run_id, *parts)

    def state_path(self, run_id: str) -> Path:
        return self.run_dir(run_id, "state.json")

    def save(self, state: RunState) -> Path:
        state.updated_at = utc_now()
        payload = state.to_dict()
        payload["schema_version"] = 1
        payload["checksum"] = sha256_text(canonical_json(payload))
        path = self.state_path(state.run_id)
        _atomic_write_json(path, payload)
        return path

    def load(self, run_id: str) -> RunState:
        path = self.state_path(run_id)
        payload = json.loads(path.read_text(encoding="utf-8"))
        checksum = payload.get("checksum")
        payload.pop("checksum", None)
        payload.pop("schema_version", None)
        if checksum is not None and checksum != sha256_text(canonical_json({**payload, "schema_version": 1})):
            raise ValueError(f"State checksum mismatch for run {run_id}")
        return RunState.from_dict(payload)

    def exists(self, run_id: str) -> bool:
        return self.state_path(run_id).exists()

    def record_call_started(
        self,
        state: RunState,
        call_fingerprint: str,
        tool_call_id: str,
        *,
        tool_name: str | None = None,
        arguments: dict[str, Any] | None = None,
    ) -> None:
        state.attempt_counts[call_fingerprint] = state.attempt_counts.get(call_fingerprint, 0) + 1
        state.transactions[tool_call_id] = {
            "tool_call_id": tool_call_id,
            "fingerprint": call_fingerprint,
            "tool_name": tool_name,
            "arguments": arguments or {},
            "status": "started",
            "started_at": utc_now(),
        }
        self.save(state)

    def record_call_finished(
        self,
        state: RunState,
        call_fingerprint: str,
        tool_call_id: str,
        result: Any,
    ) -> None:
        transaction = state.transactions.setdefault(tool_call_id, {"tool_call_id": tool_call_id})
        transaction.update({"status": "succeeded", "result": result, "finished_at": utc_now()})
        state.successful_fingerprints[call_fingerprint] = {
            "tool_call_id": tool_call_id,
            "result": result,
            "finished_at": transaction["finished_at"],
        }
        state.budget.tool_calls_used += 1
        self.save(state)

    def record_call_failed(
        self,
        state: RunState,
        call_fingerprint: str,
        tool_call_id: str,
        error: Any,
    ) -> None:
        transaction = state.transactions.setdefault(tool_call_id, {"tool_call_id": tool_call_id})
        transaction.update({"status": "failed", "error": error, "finished_at": utc_now()})
        state.budget.tool_calls_used += 1
        self.save(state)

    def mark_interrupted(self, state: RunState) -> None:
        unknown = [
            tx for tx in state.transactions.values() if tx.get("status") == "started"
        ]
        if unknown or state.status in {RunStatus.RUNNING, RunStatus.WAITING_APPROVAL}:
            state.status = RunStatus.WAITING_RECOVERY
            state.stop_reason = StopReason.UNKNOWN_RESULT if unknown else state.stop_reason
            state.budget.pause_clock()
        self.save(state)

    def append_evidence(self, state: RunState, evidence: dict[str, Any]) -> None:
        state.evidence.append(evidence)
        state.no_progress_streak = 0
        self.save(state)

    def workspace_version(self, workspace: str | Path) -> str:
        return workspace_version(workspace)

    def update_workspace_version(self, state: RunState) -> None:
        state.workspace_version = workspace_version(state.workspace)
        self.save(state)


class ApprovalStore:
    def __init__(self, runs_root: str | Path):
        self.runs_root = Path(runs_root).resolve()

    def approvals_dir(self, run_id: str) -> Path:
        return self.runs_root / run_id / "approvals"

    def path(self, run_id: str, approval_id: str) -> Path:
        return self.approvals_dir(run_id) / f"{approval_id}.json"

    def create(
        self,
        state: RunState,
        *,
        tool_call_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        call_fingerprint: str,
        step: int,
        ttl_seconds: int,
    ) -> dict[str, Any]:
        for approval in self.find_pending(state.run_id):
            if approval.get("fingerprint") == call_fingerprint:
                return approval
        approval_id = f"appr-{uuid.uuid4().hex[:12]}"
        now = datetime.now(UTC)
        request = {
            "approval_id": approval_id,
            "run_id": state.run_id,
            "step": step,
            "tool_call_id": tool_call_id,
            "tool_name": tool_name,
            "arguments": arguments,
            "fingerprint": call_fingerprint,
            "args_hash": sha256_text(canonical_json(arguments)),
            "workspace_version": state.workspace_version,
            "status": "pending",
            "actor": None,
            "reason": None,
            "created_at": now.isoformat(),
            "expires_at": (now + timedelta(seconds=ttl_seconds)).isoformat(),
        }
        _atomic_write_json(self.path(state.run_id, approval_id), request)
        return request

    def load(self, run_id: str, approval_id: str) -> dict[str, Any]:
        return json.loads(self.path(run_id, approval_id).read_text(encoding="utf-8"))

    def save(self, request: dict[str, Any]) -> None:
        _atomic_write_json(self.path(request["run_id"], request["approval_id"]), request)

    def find_pending(self, run_id: str) -> list[dict[str, Any]]:
        directory = self.approvals_dir(run_id)
        if not directory.exists():
            return []
        return [
            json.loads(path.read_text(encoding="utf-8"))
            for path in sorted(directory.glob("appr-*.json"))
            if json.loads(path.read_text(encoding="utf-8")).get("status") == "pending"
        ]

    def decide(self, run_id: str, approval_id: str, decision: str, *, actor: str, reason: str | None = None) -> dict[str, Any]:
        if decision not in {"approve", "reject"}:
            raise ValueError("decision must be 'approve' or 'reject'")
        request = self.load(run_id, approval_id)
        request["status"] = "approved" if decision == "approve" else "rejected"
        request["actor"] = actor
        request["reason"] = reason
        request["decided_at"] = utc_now()
        self.save(request)
        return request

    def is_valid(self, request: dict[str, Any], *, workspace_version: str) -> bool:
        if request.get("status") != "approved":
            return False
        if request.get("workspace_version") != workspace_version:
            return False
        try:
            expires_at = datetime.fromisoformat(request["expires_at"])
        except (KeyError, ValueError):
            return False
        return expires_at > datetime.now(UTC)


@contextmanager
def run_lock(run_dir: str | Path) -> Iterator[None]:
    try:
        import fcntl
    except ImportError:  # pragma: no cover - Windows fallback
        yield
        return
    path = Path(run_dir) / "run.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
