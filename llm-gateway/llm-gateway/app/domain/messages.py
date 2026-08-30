"""领域消息模型：支持多模态 content parts；消息是运行时状态数组，不拼大字符串。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class TextPart:
    text: str
    type: str = "text"


@dataclass(frozen=True)
class ImagePart:
    url: str | None = None
    base64: str | None = None
    type: str = "image"


ContentPart = TextPart | ImagePart


def parse_content(content: str | list[dict[str, Any]]) -> list[ContentPart]:
    if isinstance(content, str):
        return [TextPart(text=content)]
    parts: list[ContentPart] = []
    for item in content:
        t = item.get("type", "text")
        if t == "image":
            parts.append(ImagePart(url=item.get("url"), base64=item.get("base64")))
        else:
            parts.append(TextPart(text=item.get("text", "")))
    return parts


@dataclass
class GatewayMessage:
    role: str  # system / user / assistant / tool
    content: str | list[dict[str, Any]] = ""
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None

    def content_parts(self) -> list[ContentPart]:
        return parse_content(self.content)

    def plain_text(self) -> str:
        return "".join(p.text for p in self.content_parts() if isinstance(p, TextPart))

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"role": self.role, "content": self.content}
        if self.tool_calls is not None:
            d["tool_calls"] = self.tool_calls
        if self.tool_call_id is not None:
            d["tool_call_id"] = self.tool_call_id
        return d
