"""统一错误体系 + 分阶段错误分类（PPT6 第九节错误表 + 扩展阶段）。"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any


class ErrorCode(str, Enum):
    UNKNOWN_MODEL = "unknown_model"
    UNKNOWN_PROMPT_TEMPLATE = "unknown_prompt_template"
    MISSING_PROMPT_VARIABLE = "missing_prompt_variable"
    SCHEMA_VALIDATION_FAILED = "schema_validation_failed"
    NO_COMPATIBLE_MODEL = "no_compatible_model"
    CONTEXT_OVERFLOW = "context_overflow"
    THINKING_TIMEOUT = "thinking_timeout"
    OUTPUT_TRUNCATED = "output_truncated"
    REFUSAL = "refusal"
    RATE_LIMITED = "rate_limited"
    PROVIDER_ERROR = "provider_error"
    AUTH_ERROR = "auth_error"
    INVALID_REQUEST = "invalid_request"
    BUDGET_EXHAUSTED = "budget_exhausted"
    DEADLINE_EXCEEDED = "deadline_exceeded"
    CANCELLED = "cancelled"
    SIDE_EFFECT = "side_effect"
    COMPLIANCE_CONFLICT = "compliance_conflict"
    PINNED_MODEL = "pinned_model"


class Stage(str, Enum):
    AUTH = "auth"
    REQUEST_VALIDATION = "request_validation"
    PROMPT = "prompt"
    ROUTING = "routing"
    QUEUE = "queue"
    CONNECTION = "connection"
    PRE_FIRST_TOKEN = "pre_first_token"
    THINKING = "thinking"
    STREAMING = "streaming"
    OUTPUT_VALIDATION = "output_validation"
    OUTPUT_BUDGET = "output_budget"
    CONTENT_REFUSAL = "content_refusal"
    SIDE_EFFECT = "side_effect"
    BUDGET_DEADLINE = "budget_deadline"
    COMPLIANCE = "compliance"


@dataclass(frozen=True)
class RetryDecision:
    stage: Stage
    retryable: bool
    fallbackable: bool


class GatewayError(Exception):
    """统一错误：稳定错误码 + HTTP 状态 + 阶段；details 供诊断（不暴露密钥/原文/堆栈）。"""

    def __init__(
        self,
        code: ErrorCode | str,
        message: str,
        *,
        http_status: int = 400,
        stage: Stage | None = None,
        details: dict[str, Any] | None = None,
    ):
        self.code = ErrorCode(code) if isinstance(code, str) else code
        self.message = message
        self.http_status = http_status
        self.stage = stage or _DEFAULT_STAGE.get(self.code, Stage.REQUEST_VALIDATION)
        self.details = details or {}
        super().__init__(f"{self.code.value}: {message}")

    def to_response(self) -> dict[str, Any]:
        """OpenAI 兼容错误形状：{error: {message, type, param, code, details?}}。"""
        payload: dict[str, Any] = {
            "error": {
                "message": self.message,
                "type": openai_error_type(self.code, self.stage),
                "param": None,
                "code": self.code.value,
            }
        }
        if self.details:
            payload["error"]["details"] = self.details
        return payload


# OpenAI 兼容错误类型映射（参考 1-7 的 error_type 语义）
_OPENAI_TYPES: dict[ErrorCode, str] = {
    ErrorCode.AUTH_ERROR: "authentication_error",
    ErrorCode.RATE_LIMITED: "rate_limit_error",
    ErrorCode.UNKNOWN_MODEL: "invalid_request_error",
    ErrorCode.UNKNOWN_PROMPT_TEMPLATE: "invalid_request_error",
    ErrorCode.MISSING_PROMPT_VARIABLE: "invalid_request_error",
    ErrorCode.SCHEMA_VALIDATION_FAILED: "invalid_request_error",
    ErrorCode.NO_COMPATIBLE_MODEL: "invalid_request_error",
    ErrorCode.CONTEXT_OVERFLOW: "invalid_request_error",
    ErrorCode.INVALID_REQUEST: "invalid_request_error",
    ErrorCode.REFUSAL: "content_filter",
    ErrorCode.CANCELLED: "cancelled_error",
}


def openai_error_type(code: ErrorCode, stage: Stage | None) -> str:
    if code in _OPENAI_TYPES:
        return _OPENAI_TYPES[code]
    if stage in (Stage.CONNECTION, Stage.PRE_FIRST_TOKEN, Stage.THINKING, Stage.STREAMING, Stage.OUTPUT_BUDGET):
        return "api_error"
    return "server_error"


# 每个错误码的默认阶段
_DEFAULT_STAGE: dict[ErrorCode, Stage] = {
    ErrorCode.AUTH_ERROR: Stage.AUTH,
    ErrorCode.INVALID_REQUEST: Stage.REQUEST_VALIDATION,
    ErrorCode.UNKNOWN_MODEL: Stage.ROUTING,
    ErrorCode.NO_COMPATIBLE_MODEL: Stage.ROUTING,
    ErrorCode.UNKNOWN_PROMPT_TEMPLATE: Stage.PROMPT,
    ErrorCode.MISSING_PROMPT_VARIABLE: Stage.PROMPT,
    ErrorCode.CONTEXT_OVERFLOW: Stage.REQUEST_VALIDATION,
    ErrorCode.PROVIDER_ERROR: Stage.CONNECTION,
    ErrorCode.RATE_LIMITED: Stage.PRE_FIRST_TOKEN,
    ErrorCode.THINKING_TIMEOUT: Stage.THINKING,
    ErrorCode.OUTPUT_TRUNCATED: Stage.OUTPUT_BUDGET,
    ErrorCode.SCHEMA_VALIDATION_FAILED: Stage.OUTPUT_VALIDATION,
    ErrorCode.REFUSAL: Stage.CONTENT_REFUSAL,
    ErrorCode.CANCELLED: Stage.STREAMING,
    ErrorCode.SIDE_EFFECT: Stage.SIDE_EFFECT,
    ErrorCode.BUDGET_EXHAUSTED: Stage.BUDGET_DEADLINE,
    ErrorCode.DEADLINE_EXCEEDED: Stage.BUDGET_DEADLINE,
    ErrorCode.COMPLIANCE_CONFLICT: Stage.COMPLIANCE,
    ErrorCode.PINNED_MODEL: Stage.COMPLIANCE,
}


class ErrorClassifier:
    """先分类，再决定是否重试（1.2 章 19 页 / PPT6 第九节）。"""

    # 允许有界重试的错误（重试的是暂时性故障）
    RETRYABLE_CODES = {
        ErrorCode.PROVIDER_ERROR,     # 连接失败 / 短暂 5xx
        ErrorCode.RATE_LIMITED,       # 首 token 前 429 / 过载
        ErrorCode.THINKING_TIMEOUT,   # 思考阶段超时（首内容前）
        ErrorCode.OUTPUT_TRUNCATED,   # 预算截断：扩大预算/拆分任务后有限重试
    }

    # 允许换模型（fallback）的错误
    FALLBACKABLE_CODES = {
        ErrorCode.PROVIDER_ERROR,
        ErrorCode.RATE_LIMITED,
        ErrorCode.THINKING_TIMEOUT,
    }

    # 禁止机械重试/fallback 的错误（1.3 章 35 页黑名单）
    NON_RETRYABLE_CODES = {
        ErrorCode.AUTH_ERROR,
        ErrorCode.INVALID_REQUEST,
        ErrorCode.UNKNOWN_MODEL,
        ErrorCode.NO_COMPATIBLE_MODEL,
        ErrorCode.UNKNOWN_PROMPT_TEMPLATE,
        ErrorCode.MISSING_PROMPT_VARIABLE,
        ErrorCode.SCHEMA_VALIDATION_FAILED,
        ErrorCode.REFUSAL,
        ErrorCode.CONTEXT_OVERFLOW,
        ErrorCode.BUDGET_EXHAUSTED,
        ErrorCode.DEADLINE_EXCEEDED,
        ErrorCode.SIDE_EFFECT,
        ErrorCode.COMPLIANCE_CONFLICT,
        ErrorCode.PINNED_MODEL,
        ErrorCode.CANCELLED,
    }

    def classify(self, error: GatewayError) -> RetryDecision:
        code = error.code
        return RetryDecision(
            stage=error.stage,
            retryable=code in self.RETRYABLE_CODES,
            fallbackable=code in self.FALLBACKABLE_CODES,
        )
