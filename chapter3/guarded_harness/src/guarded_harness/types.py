from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any


class RunStatus(str, Enum):
    CREATED = "created"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    WAITING_RECOVERY = "waiting_recovery"
    COMPLETED = "completed"
    STOPPED = "stopped"
    FAILED = "failed"
    CANCELLED = "cancelled"


class StopReason(str, Enum):
    MAX_STEPS = "MAX_STEPS"
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"
    NO_PROGRESS = "NO_PROGRESS"
    APPROVAL_REJECTED = "APPROVAL_REJECTED"
    STALE_APPROVAL = "STALE_APPROVAL"
    UNKNOWN_RESULT = "UNKNOWN_RESULT"
    COMPLETION_UNPROVEN = "COMPLETION_UNPROVEN"
    CANCELLED = "CANCELLED"


class GateDecisionType(str, Enum):
    ALLOW = "allow"
    DENY = "deny"
    REQUIRE_APPROVAL = "require_approval"


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(slots=True)
class TaskConfig:
    name: str
    description: str = ""
    allowed_read: tuple[str, ...] = ("**",)
    allowed_write: tuple[str, ...] = ("**",)
    denied_read: tuple[str, ...] = (".env", ".git/**", ".git")
    denied_write: tuple[str, ...] = (".env", ".git/**", ".git")
    allowed_commands: tuple[tuple[str, ...], ...] = ()
    approval_tools: frozenset[str] = frozenset({"write_file", "apply_patch", "run_test", "run_command"})
    deliverables: tuple[str, ...] = ()
    completion_mode: str = "none"
    require_git_diff: bool = False
    max_steps: int = 10
    max_tool_calls: int = 50
    max_tokens: int = 100_000
    max_seconds: float = 600.0
    max_command_seconds: float = 30.0
    max_output_chars: int = 12_000
    approval_ttl_seconds: int = 86_400


@dataclass(slots=True)
class Budget:
    max_steps: int = 10
    max_tool_calls: int = 50
    max_tokens: int = 100_000
    max_seconds: float = 600.0
    steps_used: int = 0
    tool_calls_used: int = 0
    tokens_used: int = 0
    started_at: str = field(default_factory=utc_now)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Budget":
        allowed = {field_name for field_name in cls.__dataclass_fields__}
        return cls(**{key: value for key, value in data.items() if key in allowed})


@dataclass(slots=True)
class GateDecision:
    decision: GateDecisionType
    rule: str
    reason: str
    fingerprint: str
    approval_id: str | None = None
    error_code: str | None = None
    started: bool = False

    @property
    def allowed(self) -> bool:
        return self.decision is GateDecisionType.ALLOW

    @property
    def needs_approval(self) -> bool:
        return self.decision is GateDecisionType.REQUIRE_APPROVAL

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["decision"] = self.decision.value
        return data


@dataclass(slots=True)
class ToolOutcome:
    ok: bool
    output: Any
    observation: str
    started: bool = False
    error_code: str | None = None
    error_message: str | None = None
    evidence: dict[str, Any] | None = None
    is_final_answer: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class HarnessResult:
    run_id: str
    status: RunStatus
    stop_reason: StopReason | None = None
    output: Any = None
    approval_id: str | None = None
    message: str | None = None
    state_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["status"] = self.status.value
        data["stop_reason"] = self.stop_reason.value if self.stop_reason else None
        return data


@dataclass(slots=True)
class RunState:
    run_id: str
    task_name: str
    task: str
    workspace: str
    status: RunStatus = RunStatus.CREATED
    stop_reason: StopReason | None = None
    step: int = 0
    plan: list[str] = field(default_factory=list)
    budget: Budget = field(default_factory=Budget)
    evidence: list[dict[str, Any]] = field(default_factory=list)
    transactions: dict[str, dict[str, Any]] = field(default_factory=dict)
    attempt_counts: dict[str, int] = field(default_factory=dict)
    successful_fingerprints: dict[str, dict[str, Any]] = field(default_factory=dict)
    pending_approval: dict[str, Any] | None = None
    pending_batch: dict[str, Any] | None = None
    workspace_version: str = ""
    history: list[dict[str, Any]] = field(default_factory=list)
    no_progress_streak: int = 0
    output: Any = None
    checks: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["status"] = self.status.value
        data["stop_reason"] = self.stop_reason.value if self.stop_reason else None
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RunState":
        data = dict(data)
        data["status"] = RunStatus(data["status"])
        data["stop_reason"] = StopReason(data["stop_reason"]) if data.get("stop_reason") else None
        data["budget"] = Budget.from_dict(data.get("budget", {}))
        allowed = {field_name for field_name in cls.__dataclass_fields__}
        return cls(**{key: value for key, value in data.items() if key in allowed})
