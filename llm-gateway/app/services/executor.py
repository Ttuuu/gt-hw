"""执行器：Template Method —— 普通/流式共享编排链，仅执行细节不同（PPT6 小结 5）。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any, AsyncIterator

if TYPE_CHECKING:  # 避免循环导入
    from .gateway import GatewayService, Plan


class Executor(ABC):
    def __init__(self, gateway: "GatewayService"):
        self.gateway = gateway

    @abstractmethod
    def execute(self, plan: "Plan") -> Any: ...


class NormalExecutor(Executor):
    """同步链路：请求 → 上游 → 完整响应 → 翻译回统一结果；是 fallback/重试策略的基准。"""

    async def execute(self, plan: "Plan"):
        return await self.gateway._chat_impl(plan)


class StreamingExecutor(Executor):
    """流式链路：边接收边转发；维护 has_first_content_delta；单一终态；首块后禁止换模型。
    非 async 方法：直接返回 async generator（_stream_impl），供 GatewayService 异步迭代。"""

    def execute(self, plan: "Plan") -> AsyncIterator:
        return self.gateway._stream_impl(plan)
