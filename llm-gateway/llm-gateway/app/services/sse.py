"""SSE 编码器（纯函数，1.3 章 15 页）+ 解析器（拆包/粘包，测试用）。心跳不占业务 seq。"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from ..domain.run_event import RunEvent


def encode_sse(event: RunEvent) -> bytes:
    payload = json.dumps(event.to_dict(), ensure_ascii=False)
    lines = [
        f"id: {event.seq}",
        f"event: {event.type}",
        "data: " + payload,
        "",
        "",
    ]
    return "\n".join(lines).encode("utf-8")


def encode_heartbeat() -> bytes:
    return b": heartbeat\n\n"


def parse_sse(text: str) -> list[RunEvent]:
    """测试/客户端用：解析一段 SSE 文本（可含多条事件）。"""
    events: list[RunEvent] = []
    for raw in text.split("\n\n"):
        if not raw.strip():
            continue
        event_id: int | None = None
        event_type: str | None = None
        data_lines: list[str] = []
        for line in raw.splitlines():
            if line.startswith("id:"):
                event_id = int(line[3:].strip())
            elif line.startswith("event:"):
                event_type = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if not data_lines or event_type is None:
            continue
        payload = json.loads("\n".join(data_lines))
        events.append(RunEvent(
            run_id=payload["run_id"],
            seq=payload.get("seq", event_id or 0),
            type=event_type,
            data=payload.get("data", {}),
            schema_version=payload.get("schema_version", "1"),
        ))
    return events


class SSEParser:
    """无限字节流 + 状态机：处理拆包/粘包（1.3 章 09）。
    按字节缓冲，仅对完整 SSE 帧（\n\n 分隔）解码，避免 UTF-8 多字节字符被切坏。"""

    def __init__(self):
        self._buffer = b""

    def feed_bytes(self, data: bytes) -> list[RunEvent]:
        self._buffer += data
        events: list[RunEvent] = []
        while b"\n\n" in self._buffer:
            chunk, self._buffer = self._buffer.split(b"\n\n", 1)
            events.extend(parse_sse(chunk.decode("utf-8", "replace") + "\n\n"))
        return events
