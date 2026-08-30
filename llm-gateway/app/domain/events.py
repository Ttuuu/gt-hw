"""内部流式事件（供应商协议在 Adapter 处终止，对外统一为这些事件）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class StreamEventType:
    REASONING_DELTA = "reasoning_delta"
    DELTA = "delta"
    TOOL_CALL = "tool_call"
    USAGE = "usage"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StreamEvent:
    type: str
    data: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def delta(cls, text: str) -> "StreamEvent":
        return cls(StreamEventType.DELTA, {"delta": text})

    @classmethod
    def reasoning_delta(cls, text: str) -> "StreamEvent":
        return cls(StreamEventType.REASONING_DELTA, {"delta": text})

    @classmethod
    def usage(cls, usage: dict[str, Any]) -> "StreamEvent":
        return cls(StreamEventType.USAGE, {"usage": usage})

    @classmethod
    def done(cls) -> "StreamEvent":
        return cls(StreamEventType.DONE, {})

    @classmethod
    def failed(cls, code: str, stage: str | None = None) -> "StreamEvent":
        data: dict[str, Any] = {"code": code}
        if stage:
            data["stage"] = stage
        return cls(StreamEventType.FAILED, data)
