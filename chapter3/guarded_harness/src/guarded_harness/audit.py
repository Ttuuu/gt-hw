from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .types import utc_now


class AuditLog:
    """Append-only JSONL audit log.

    Each call writes exactly one complete line and fsyncs it before returning.
    Existing lines are never rewritten by this class.
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch(exist_ok=True)

    def _next_sequence(self) -> int:
        with self.path.open("rb") as handle:
            return sum(1 for _ in handle) + 1

    def append(self, event_type: str, *, run_id: str, **fields: Any) -> dict[str, Any]:
        event = {
            "event_type": event_type,
            "run_id": run_id,
            "sequence": self._next_sequence(),
            "timestamp": utc_now(),
            **fields,
        }
        encoded = json.dumps(event, ensure_ascii=False, sort_keys=True, default=str)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(encoded + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        return event

    def read(self, run_id: str | None = None) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        with self.path.open(encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                event = json.loads(line)
                if run_id is None or event.get("run_id") == run_id:
                    events.append(event)
        return events

    def trace(self, run_id: str, tool_call_id: str | None = None) -> list[dict[str, Any]]:
        events = self.read(run_id)
        if tool_call_id is not None:
            events = [event for event in events if event.get("tool_call_id") == tool_call_id]
        return events
