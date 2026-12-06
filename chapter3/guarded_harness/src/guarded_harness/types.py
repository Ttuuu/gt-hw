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
    approval_required: bool = True

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["allowed_read"] = list(self.allowed_read)
        data["allowed_write"] = list(self.allowed_write)
        data["denied_read"] = list(self.denied_read)
        data["denied_write"] = list(self.denied_write)
        data["allowed_commands"] = [list(command) for command in self.allowed_commands]
        data["approval_tools"] = sorted(self.approval_tools)
        data["deliverables"] = list(self.deliverables)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TaskConfig":
        data = dict(data)
        data["allowed_read"] = tuple(data.get("allowed_read", ("**",)))
        data["allowed_write"] = tuple(data.get("allowed_write", ("**",)))
        data["denied_read"] = tuple(data.get("denied_read", ()))
        data["denied_write"] = tuple(data.get("denied_write", ()))
        data["allowed_commands"] = tuple(tuple(command) for command in data.get("allowed_commands", ()))
        data["approval_tools"] = frozenset(data.get("approval_tools", ()))
        data["deliverables"] = tuple(data.get("deliverables", ()))
        allowed = {field_name for field_name in cls.__dataclass_fields__}
        return cls(**{key: value for key, value in data.items() if key in allowed})


@dataclass(slots=True)
class UserRequest:
    instruction: str
    logs: tuple[str, ...] = ()
    actual_errors: tuple[str, ...] = ()
    reproduction_steps: tuple[str, ...] = ()
    write_policy: str = "approval"
    allowed_write: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.write_policy not in {"deny", "approval", "direct"}:
            raise ValueError("write_policy must be deny, approval or direct")
        if not self.instruction.strip():
            raise ValueError("instruction must not be empty")

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["logs"] = list(self.logs)
        data["actual_errors"] = list(self.actual_errors)
        data["reproduction_steps"] = list(self.reproduction_steps)
        data["allowed_write"] = list(self.allowed_write)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "UserRequest":
        data = dict(data)
        data["logs"] = tuple(data.get("logs", ()))
        data["actual_errors"] = tuple(data.get("actual_errors", ()))
        data["reproduction_steps"] = tuple(data.get("reproduction_steps", ()))
        data["allowed_write"] = tuple(data.get("allowed_write", ()))
        return cls(**data)

    def render_prompt(self) -> str:
        def bullets(values: tuple[str, ...]) -> str:
            return "\n".join(f"- {value}" for value in values) if values else "- (not provided)"

        return (
            "用户任务：\n"
            f"{self.instruction.strip()}\n\n"
            "运行日志：\n"
            f"{bullets(self.logs)}\n\n"
            "实际报错：\n"
            f"{bullets(self.actual_errors)}\n\n"
            "复现步骤：\n"
            f"{bullets(self.reproduction_steps)}\n\n"
            "写入策略：\n"
            f"- policy: {self.write_policy}\n"
            f"- allowed_write: {list(self.allowed_write)}\n\n"
            "必须先读取源码并用工具复现失败；没有证据时不要猜测修改位置。"
        )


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
    paused_seconds: float = 0.0
    paused_since: str | None = None

    def pause_clock(self, now: datetime | None = None) -> None:
        """Pause the active-time clock without discarding elapsed work time."""
        if self.paused_since is None:
            self.paused_since = (now or datetime.now(UTC)).isoformat()

    def resume_clock(self, now: datetime | None = None) -> None:
        """Resume the active-time clock and accumulate the paused interval."""
        if self.paused_since is None:
            return
        current = now or datetime.now(UTC)
        try:
            paused_at = _parse_datetime(self.paused_since)
        except ValueError:
            self.paused_since = None
            return
        self.paused_seconds += max(0.0, (current - paused_at).total_seconds())
        self.paused_since = None

    def elapsed_seconds(self, now: datetime | None = None) -> float:
        """Return wall-clock time minus explicitly paused intervals."""
        current = now or datetime.now(UTC)
        try:
            started_at = _parse_datetime(self.started_at)
        except ValueError:
            return 0.0
        wall_seconds = max(0.0, (current - started_at).total_seconds())
        paused_seconds = self.paused_seconds
        if self.paused_since is not None:
            try:
                paused_at = _parse_datetime(self.paused_since)
            except ValueError:
                pass
            else:
                paused_seconds += max(0.0, (current - paused_at).total_seconds())
        return max(0.0, wall_seconds - paused_seconds)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Budget":
        allowed = {field_name for field_name in cls.__dataclass_fields__}
        return cls(**{key: value for key, value in data.items() if key in allowed})


def _parse_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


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
    task_config: dict[str, Any] = field(default_factory=dict)
    user_request: dict[str, Any] = field(default_factory=dict)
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
