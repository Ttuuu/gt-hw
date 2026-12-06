from __future__ import annotations

import os
from typing import Any

from smolagents.models import ChatMessage, ChatMessageToolCall, ChatMessageToolCallFunction, MessageRole, Model


class ScriptedModel(Model):
    """Deterministic model used by tests and offline demos."""

    def __init__(self, script: list[dict[str, Any]], *, model_id: str = "scripted-model"):
        super().__init__(model_id=model_id)
        self.script = list(script)
        self.index = 0

    def generate(self, messages, stop_sequences=None, response_format=None, tools_to_call_from=None, **kwargs):
        if self.index >= len(self.script):
            return ChatMessage(
                role=MessageRole.ASSISTANT,
                content="No scripted response remains.",
            )
        item = self.script[self.index]
        self.index += 1
        tool = item.get("tool")
        args = item.get("args", {})
        if tool is None:
            return ChatMessage(role=MessageRole.ASSISTANT, content=str(item.get("content", "")))
        return ChatMessage(
            role=MessageRole.ASSISTANT,
            content=item.get("content"),
            tool_calls=[
                ChatMessageToolCall(
                    function=ChatMessageToolCallFunction(name=tool, arguments=args),
                    id=item.get("id", f"call-{self.index}"),
                    type="function",
                )
            ],
        )


def build_model(mode: str = "fake", script: list[dict[str, Any]] | None = None) -> Model:
    if mode == "fake":
        return ScriptedModel(script or [])
    if mode != "openai":
        raise ValueError(f"Unsupported model mode: {mode}")

    from smolagents.models import OpenAIModel

    model_id = os.environ.get("GUARDED_HARNESS_MODEL_ID")
    api_base = os.environ.get("GUARDED_HARNESS_API_BASE")
    api_key = os.environ.get("GUARDED_HARNESS_API_KEY") or os.environ.get("DEEPSEEK_API_KEY")
    if not model_id or not api_key:
        raise RuntimeError(
            "Real-model mode requires GUARDED_HARNESS_MODEL_ID and "
            "GUARDED_HARNESS_API_KEY (or DEEPSEEK_API_KEY)"
        )
    return OpenAIModel(model_id=model_id, api_base=api_base, api_key=api_key)
