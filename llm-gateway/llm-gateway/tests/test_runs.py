"""Run 生命周期：创建/订阅/取消分离 + 取消状态机 + 事件重放（1.3 章 5.5/7.4/8.4）。"""
from __future__ import annotations

import asyncio

from app.domain.messages import GatewayMessage
from app.domain.model_request import GatewayRequest
from app.domain.run_event import EventType
from app.services.runs import RunStatus, RunStore
from tests.conftest import get_adapter


def req() -> GatewayRequest:
    return GatewayRequest(
        logical_model="fast-chat",
        messages=[GatewayMessage(role="user", content="run task")],
        stream=True,
        trace_id="trace-run",
    )


async def wait_terminal(store, run_id, timeout=2.0):
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        state = store.get_state(run_id)
        if state and state.status in RunStatus.TERMINAL:
            return state
        await asyncio.sleep(0.01)
    raise AssertionError("run did not reach terminal state")


async def test_create_run_and_events_sequence(container):
    run_id = await container.run_manager.start(req())
    state = await wait_terminal(container.runs, run_id)
    assert state.status == RunStatus.COMPLETED
    types = [e.type for e in state.events]
    assert types[0] == EventType.RUN_STARTED
    assert types[-1] == EventType.RUN_COMPLETED
    # seq 单调递增
    seqs = [e.seq for e in state.events]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    # 单一终态
    terminal = [t for t in types if t in EventType.TERMINAL]
    assert len(terminal) == 1


async def test_subscribe_replays_after_seq(container):
    run_id = await container.run_manager.start(req())
    await wait_terminal(container.runs, run_id)
    replayed = container.runs.get_events_after(run_id, 0)  # seq 从 1 开始（run.started=seq 0）
    assert replayed[0].seq == 1
    assert replayed[0].type == EventType.TEXT_DELTA


async def test_cancel_state_machine(container, adapters):
    get_adapter(adapters, "fast-chat").set_behavior(delay=0.2)  # 慢响应便于取消
    run_id = await container.runs.create_run()
    # 直接驱动一次流式执行，模拟取消
    task = asyncio.create_task(container.run_manager._execute(run_id, req()))
    await asyncio.sleep(0.05)
    ok = await container.runs.cancel(run_id)
    assert ok
    state = container.runs.get_state(run_id)
    assert state.status == RunStatus.CANCELLING
    await task
    state = await wait_terminal(container.runs, run_id)
    assert state.status == RunStatus.CANCELLED
    types = [e.type for e in state.events]
    assert types[-1] == EventType.RUN_CANCELLED


async def test_cancel_cas_rejects_wrong_state():
    store = RunStore()
    run_id = await store.create_run()
    await store.mark_terminal(run_id, RunStatus.COMPLETED, {})
    assert await store.cancel(run_id) is False  # 已终态不能再取消


async def test_unknown_run_events(container):
    state = container.runs.get_state("nope")
    assert state is None
