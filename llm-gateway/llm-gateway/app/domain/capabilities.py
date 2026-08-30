"""功能能力枚举：协议层面的能力，与模态、思考正交。"""
from __future__ import annotations

from enum import Enum


class Capability(str, Enum):
    STREAMING = "streaming"
    STRUCTURED_OUTPUT = "structured_output"
    TOOL_CALLING = "tool_calling"
