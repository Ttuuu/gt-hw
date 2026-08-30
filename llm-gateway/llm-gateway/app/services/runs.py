"""Run Store 与 Run Manager：创建/订阅/控制分离 + 取消状态机 + 事件重放（1.3 章 11/21/31/36）。"""
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, AsyncIterator

from ..domain.run_event import EventType, RunEvent


class RunStatus(str, Enum):
    CREATED = "created"
    RUNNING = "running"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    FAILED = "failed"

    TERMINAL = {CANCELLED, COMPLETED, FAILED}


@dataclass
class RunState:
    run_id: str
    status: RunStatus = RunStatus.CREATED
    events: list[RunEvent] = field(default_factory=list)
    last_seq: int = -1
    cancel_requested: asyncio.Event = field(default_factory=asyncio.Event)


class RunStore:
    def __init__(self):
        self._runs: dict[str, RunState] = {}
        self._subscribers: dict[str, set[asyncio.Queue]] = {}
        self._lock = asyncio.Lock()

    async def create_run(self, run_id: str | None = None) -> str:
        rid = run_id or uuid.uuid4().hex[:12]
        self._runs[rid] = RunState(run_id=rid, status=RunStatus.CREATED)
        self._subscribers[rid] = set()
        await self.append(rid, EventType.RUN_STARTED, {"task": "started"})
        await self._set_status(rid, RunStatus.RUNNING)
        return rid

    async def append(self, run_id: str, type: str, data: dict[str, Any]) -> RunEvent:
        state = self._runs[run_id]
        state.last_seq += 1
        event = RunEvent(run_id=run_id, seq=state.last_seq, type=type, data=data)
        state.events.append(event)
        await self._broadcast(event)
        return event

    async def _broadcast(self, event: RunEvent) -> None:
        for q in list(self._subscribers.get(event.run_id, ())):
            q.put_nowait(event)

    async def _set_status(self, run_id: str, status: RunStatus) -> None:
        self._runs[run_id].status = status

    async def cancel(self, run_id: str) -> bool:
        """CAS：created/running → cancelling。返回是否成功进入取消流程。"""
        state = self._runs.get(run_id)
        if state is None:
            return False
        if state.status not in (RunStatus.CREATED, RunStatus.RUNNING):
            return False
        await self._set_status(run_id, RunStatus.CANCELLING)
        state.cancel_requested.set()
        return True

    def is_cancelled(self, run_id: str) -> bool:
        return self._runs[run_id].cancel_requested.is_set()

    async def mark_terminal(self, run_id: str, status: RunStatus, data: dict[str, Any] | None = None) -> None:
        state = self._runs.get(run_id)
        if state is None or state.status in RunStatus.TERMINAL:
            return
        if status == RunStatus.CANCELLED:
            await self._set_status(run_id, RunStatus.CANCELLED)
            await self.append(run_id, EventType.RUN_CANCELLED, data or {})
        elif status == RunStatus.COMPLETED:
            await self._set_status(run_id, RunStatus.COMPLETED)
            await self.append(run_id, EventType.RUN_COMPLETED, data or {})
        else:
            await self._set_status(run_id, RunStatus.FAILED)
            await self.append(run_id, EventType.RUN_FAILED, data or {})

    def get_events_after(self, run_id: str, seq: int) -> list[RunEvent]:
        """事件重放：SELECT ... seq > last（1.3 章 36）。"""
        state = self._runs.get(run_id)
        if state is None:
            return []
        return [e for e in state.events if e.seq > seq]

    def get_state(self, run_id: str) -> RunState | None:
        return self._runs.get(run_id)

    async def subscribe(self, run_id: str, last_seq: int = -1) -> AsyncIterator[RunEvent]:
        """订阅：先重放 last_seq 之后的事件（含终态，重放完即结束），再实时推送。"""
        q: asyncio.Queue[RunEvent] = asyncio.Queue()
        self._subscribers.setdefault(run_id, set()).add(q)
        try:
            for e in self.get_events_after(run_id, last_seq):
                yield e
                if e.type in EventType.TERMINAL:
                    return
            while True:
                event = await q.get()
                yield event
                if event.type in EventType.TERMINAL:
                    break
        finally:
            self._subscribers.get(run_id, set()).discard(q)


class RunManager:
    """把 Gateway 的流式输出转换为 Harness Run 事件（创建/订阅/控制分离，1.3 章 5.5）。"""

    def __init__(self, store: RunStore, gateway: "GatewayService"):
        self.store = store
        self.gateway = gateway

    async def start(self, request: "GatewayRequest") -> str:
        run_id = await self.store.create_run()
        asyncio.create_task(self._execute(run_id, request))
        return run_id

    async def _execute(self, run_id: str, request: "GatewayRequest") -> None:
        usage: dict[str, Any] = {}
        try:
            async for ev in self.gateway.stream(request):
                if await self._check_cancel(run_id):
                    return
                if ev.type in ("delta", "reasoning_delta"):
                    await self.store.append(run_id, EventType.TEXT_DELTA, {"delta": ev.data.get("delta", "")})
                elif ev.type == "usage":
                    usage.update(ev.data.get("usage", {}))
                elif ev.type == "done":
                    await self.store.mark_terminal(run_id, RunStatus.COMPLETED, {"usage": usage})
                    return
                elif ev.type == "failed":
                    await self.store.mark_terminal(run_id, RunStatus.FAILED, {"code": ev.data.get("code")})
                    return
        except Exception as e:  # noqa: BLE001 失败终态（不暴露内部堆栈）
            await self.store.mark_terminal(run_id, RunStatus.FAILED, {"code": getattr(e, "code", "internal_error").value if hasattr(getattr(e, "code", None), "value") else "internal_error"})

    async def _check_cancel(self, run_id: str) -> bool:
        if self.store.is_cancelled(run_id):
            await self.store.mark_terminal(run_id, RunStatus.CANCELLED, {"cancelled_at": "gateway"})
            return True
        return False
