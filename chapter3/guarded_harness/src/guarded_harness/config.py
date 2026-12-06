from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from .types import TaskConfig, UserRequest


def default_config_path() -> Path:
    return Path(__file__).resolve().parents[2] / "config" / "tasks.yaml"


def load_task_config(name: str, path: str | Path | None = None) -> TaskConfig:
    config_path = Path(path) if path is not None else default_config_path()
    data = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    if name not in data:
        raise ValueError(f"Unknown task '{name}'. Available: {', '.join(sorted(data))}")
    entry = data[name]
    return TaskConfig(
        name=name,
        description=str(entry.get("description", "")),
        allowed_read=tuple(entry.get("allowed_read", ["**"])),
        allowed_write=tuple(entry.get("allowed_write", ["**"])),
        denied_read=tuple(entry.get("denied_read", ())),
        denied_write=tuple(entry.get("denied_write", ())),
        allowed_commands=tuple(tuple(command) for command in entry.get("allowed_commands", [])),
        approval_tools=frozenset(entry.get("approval_tools", [])),
        deliverables=tuple(entry.get("deliverables", [])),
        completion_mode=str(entry.get("completion_mode", "none")),
        require_git_diff=bool(entry.get("require_git_diff", False)),
        max_steps=int(entry.get("max_steps", 10)),
        max_tool_calls=int(entry.get("max_tool_calls", 50)),
        max_tokens=int(entry.get("max_tokens", 100_000)),
        max_seconds=float(entry.get("max_seconds", 600)),
        max_command_seconds=float(entry.get("max_command_seconds", 30)),
        max_output_chars=int(entry.get("max_output_chars", 12_000)),
        approval_ttl_seconds=int(entry.get("approval_ttl_seconds", 86_400)),
        approval_required=bool(entry.get("approval_required", True)),
    )


def task_names(path: str | Path | None = None) -> list[str]:
    config_path = Path(path) if path is not None else default_config_path()
    data = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    return sorted(data)


def apply_user_request(task: TaskConfig, request: UserRequest) -> TaskConfig:
    """Apply user-supplied write scope and approval policy to a task config."""
    from dataclasses import replace

    if request.write_policy == "deny":
        return replace(task, allowed_write=(), approval_required=False)
    if request.write_policy == "direct":
        return replace(task, allowed_write=request.allowed_write, approval_required=False)
    return replace(task, allowed_write=request.allowed_write, approval_required=True)
