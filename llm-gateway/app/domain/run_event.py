"""Harness Event 协议：schema_version/run_id+seq/type/created_at/data（1.3 章 8+2 事件类型）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


class EventType:
    RUN_STARTED = "run.started"
    TEXT_DELTA = "text.delta"
    TOOL_STARTED = "tool.started"
    TOOL_COMPLETED = "tool.completed"
    RUN_RETRYING = "run.retrying"
    RUN_COMPLETED = "run.completed"
    RUN_FAILED = "run.failed"
    RUN_CANCELLED = "run.cancelled"

    TERMINAL = {RUN_COMPLETED, RUN_FAILED, RUN_CANCELLED}
    ALL = {
        RUN_STARTED, TEXT_DELTA, TOOL_STARTED, TOOL_COMPLETED,
        RUN_RETRYING, RUN_COMPLETED, RUN_FAILED, RUN_CANCELLED,
    }


@dataclass
class RunEvent:
    run_id: str
    seq: int
    type: str
    data: dict[str, Any] = field(default_factory=dict)
    schema_version: str = "1"
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "seq": self.seq,
            "type": self.type,
            "created_at": self.created_at.isoformat(),
            "data": self.data,
        }
