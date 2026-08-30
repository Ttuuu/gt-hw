"""GatewayService：门面。chat/stream 编排（解析→路由→执行→结构化校验→记账），重试与 fallback 分离（2.7 节）。"""
from __future__ import annotations

import asyncio
import logging
import random
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable

logger = logging.getLogger("llm-gateway")

from ..core.errors import ErrorCode, ErrorClassifier, GatewayError, RetryDecision, Stage
from ..core.ratelimit import ModelRateLimiter
from ..domain.events import StreamEvent, StreamEventType
from ..domain.messages import GatewayMessage
from ..domain.model_request import GatewayRequest, ModelNeeds, ThinkingMode
from ..domain.result import FinishReason, GatewayResult, Usage
from .adapters import ProviderAdapter, ProviderFactory, ProviderResponse
from .context import ContextPlan, ContextPlanner, TokenEstimate
from .executor import NormalExecutor, StreamingExecutor
from .fallback import CallContext, FallbackPolicy
from .prompts import PromptService, RenderedPrompt
from .registry import ModelRegistry
from .router import ModelRouter, ResolvedModel
from .structured import StructuredOutputService, ValidationResult
from .usage import CallRecord, UsageService


class BackoffPolicy:
    """有边界退避：max attempts + exp backoff + jitter（1.2 章 20 页）。可注入 clock/sleep 供测试。"""

    def __init__(
        self,
        base: float = 0.5,
        cap: float = 8.0,
        jitter: float = 0.2,
        max_attempts: int = 3,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rng: random.Random | None = None,
    ):
        self.base = base
        self.cap = cap
        self.jitter = jitter
        self.max_attempts = max_attempts
        self.sleep = sleep
        self.rng = rng or random.Random()

    def delay(self, attempt: int) -> float:
        return min(self.cap, self.base * (2 ** attempt)) + self.rng.uniform(0, self.jitter)

    async def wait(self, attempt: int) -> None:
        await self.sleep(self.delay(attempt))


@dataclass
class Plan:
    request: GatewayRequest
    needs: ModelNeeds
    rendered: RenderedPrompt | None
    estimate: TokenEstimate
    resolved: ResolvedModel
    context_plan: ContextPlan
    deadline_ms: float
    messages: list[GatewayMessage] = field(default_factory=list)


class GatewayService:
    def __init__(
        self,
        *,
        registry: ModelRegistry,
        router: ModelRouter,
        prompts: PromptService,
        structured: StructuredOutputService,
        planner: ContextPlanner,
        factory: ProviderFactory,
        usage: UsageService,
        classifier: ErrorClassifier | None = None,
        fallback_policy: FallbackPolicy | None = None,
        backoff: BackoffPolicy | None = None,
        repair_max_attempts: int = 2,
        fallback_max: int = 1,
        deadline_default_ms: float = 120_000.0,
        cost_budget: float | None = None,
        thinking_budget_default: int = 2048,
        stream_checkpoint_enabled: bool = False,
        stream_checkpoint_flush_interval: float = 1.0,
        stream_checkpoint_max_chars: int = 200_000,
        model_rate_limiter: ModelRateLimiter | None = None,
        clock=time.monotonic,
    ):
        self.registry = registry
        self.router = router
        self.prompts = prompts
        self.structured = structured
        self.planner = planner
        self.factory = factory
        self.usage = usage
        self.classifier = classifier or ErrorClassifier()
        self.fallback_policy = fallback_policy or FallbackPolicy()
        self.backoff = backoff or BackoffPolicy(max_attempts=3)
        self.repair_max_attempts = repair_max_attempts
        self.fallback_max = fallback_max
        self.deadline_default_ms = deadline_default_ms
        self.cost_budget = cost_budget
        self.thinking_budget_default = thinking_budget_default
        self.stream_checkpoint_enabled = stream_checkpoint_enabled
        self.stream_checkpoint_flush_interval = stream_checkpoint_flush_interval
        self.stream_checkpoint_max_chars = stream_checkpoint_max_chars
        self.model_rate_limiter = model_rate_limiter
        self._clock = clock
        self._normal = NormalExecutor(self)
        self._stream = StreamingExecutor(self)

    # ---------- 对外入口 ----------

    async def chat(self, request: GatewayRequest) -> GatewayResult:
        plan = await self._build_plan(request)
        return await self._normal.execute(plan)

    async def stream(self, request: GatewayRequest) -> AsyncIterator[StreamEvent]:
        plan = await self._build_plan(request)
        async for ev in self._stream.execute(plan):
            yield ev

    # ---------- 计划构建 ----------

    async def _build_plan(self, request: GatewayRequest) -> Plan:
        needs = request.effective_needs()
        rendered = None
        if request.prompt_ref is not None:
            rendered = self.prompts.render(
                request.prompt_ref["name"],
                request.prompt_ref.get("version"),
                request.prompt_ref.get("variables", {}),
            )
        messages = list(request.messages)
        if rendered is not None:
            messages = [GatewayMessage(role="system", content=rendered.system_prompt)] + messages
        estimate = self.planner.estimate(rendered.system_prompt if rendered else None, request.messages)
        resolved = await self.router.resolve(request.logical_model, needs, estimate, pinned=request.pinned)
        context_plan = self.planner.plan(resolved.profile, estimate, needs)
        if not context_plan.fits:
            raise GatewayError(
                ErrorCode.CONTEXT_OVERFLOW,
                f"context overflow: input={context_plan.input_tokens} > window={resolved.profile.context.max_input_tokens}",
                http_status=422,
                details={"input_tokens": context_plan.input_tokens, "window": resolved.profile.context.max_input_tokens},
            )
        deadline_ms = request.deadline_ms if request.deadline_ms is not None else self.deadline_default_ms
        return Plan(
            request=request, needs=needs, rendered=rendered, estimate=estimate,
            resolved=resolved, context_plan=context_plan, deadline_ms=deadline_ms, messages=messages,
        )

    # ---------- 普通调用编排 ----------

    async def _chat_impl(self, plan: Plan) -> GatewayResult:
        current = plan.resolved
        attempts, retries, fallback_count = 0, 0, 0
        fallback_from: str | None = None
        started = self._clock()
        spent = 0.0
        while True:
            self._check_deadline(plan, started)
            if self.model_rate_limiter is not None:
                await self.model_rate_limiter.check(plan.request.logical_model)  # 按模型独立限流
            profile = current.profile
            adapter = self.factory.get_for(current.provider, current.resolved_model)
            generation = self._generation_params(plan.request, profile)
            thinking = self._thinking_payload(plan.needs, profile)
            schema = self._schema_dict(plan)
            mode = self.structured.attach_schema(profile, schema)
            payload = [m.to_dict() for m in plan.messages]
            if current.degraded:
                payload = self._strip_media(payload)  # 模态降级：剥离图片/音频/视频，仅留文本
            try:
                resp = await adapter.chat(payload, model=current.resolved_model, generation=generation,
                                          json_schema=mode, thinking=thinking, request_id=plan.request.trace_id)
                if resp.finish_reason == FinishReason.LENGTH:
                    # 输出被预算截断：视为失败（1.2 章 13 页），不解析残缺输出
                    raise GatewayError(ErrorCode.OUTPUT_TRUNCATED, "output truncated by max_tokens budget")
                spent += resp.usage.cost(profile.price)
                if self.cost_budget is not None and spent > self.cost_budget:
                    raise GatewayError(ErrorCode.BUDGET_EXHAUSTED, "call cost budget exceeded", http_status=429)
                result = await self._validate_and_repair(plan, adapter, current, payload, resp, generation, thinking, started, schema)
                result.attempts = attempts + 1
                result.retries = retries
                result.fallback_from = fallback_from
                result.degraded = current.degraded
                result.cost = resp.usage.cost(profile.price)
                result.latency_ms = (self._clock() - started) * 1000
                self._record(plan, result=result, status="ok", provider=profile.provider,
                             resolved=current.resolved_model, usage=result.usage, cost=result.cost,
                             attempts=result.attempts, retries=retries, fallback_from=fallback_from,
                             degraded=current.degraded)
                return result
            except Exception as e:  # noqa: BLE001 上游未知异常归一化为 GatewayError，保证统一错误协议
                if not isinstance(e, GatewayError):
                    logger.exception("unexpected chat error request_id=%s", plan.request.trace_id)
                    e = GatewayError(ErrorCode.PROVIDER_ERROR, f"upstream error: {e}")
                attempts += 1
                decision = self.classifier.classify(e)
                ctx = self._build_ctx(e, decision, fallback_count=fallback_count, has_first_content_delta=False,
                                      thinking_required=plan.needs.thinking in (ThinkingMode.REQUIRED, ThinkingMode.PREFERRED),
                                      pinned=plan.request.pinned, fallback_policy=plan.request.fallback_policy,
                                      reproducible=plan.request.reproducible, deadline_remaining_ms=self._deadline_remaining(plan, started))
                fb = self.fallback_policy.should_fallback(ctx)
                if decision.retryable and attempts < self.backoff.max_attempts:
                    retries += 1
                    await self.backoff.wait(attempts - 1)
                    continue
                if fb.allow and decision.fallbackable and not plan.request.pinned:
                    nxt = current.next_channel()  # 通道级 fallback（同逻辑模型多渠道）
                    if nxt is not None:
                        fallback_from = f"{current.provider}/{current.resolved_model}"
                        current = nxt
                    else:
                        new = await self.router.fallback(current, exclude_channel=current.channel,
                                                         needs=plan.needs, estimate=plan.estimate)
                        fallback_from = f"{current.provider}/{current.resolved_model}"
                        current = new
                    fallback_count += 1
                    continue
                self._record(plan, error=e, status="failed", provider=profile.provider,
                             resolved=current.resolved_model, attempts=attempts, retries=retries,
                             fallback_from=fallback_from)
                raise

    # ---------- 流式调用编排 ----------

    async def _stream_impl(self, plan: Plan) -> AsyncIterator[StreamEvent]:
        current = plan.resolved
        attempts, retries, fallback_count = 0, 0, 0
        fallback_from: str | None = None
        started = self._clock()
        has_first_content = False
        ttft_ms: float | None = None
        usage_dict: dict[str, Any] = {}
        checkpoint_content = ""
        last_checkpoint_flush = started
        while True:
            self._check_deadline(plan, started)
            if self.model_rate_limiter is not None:
                await self.model_rate_limiter.check(plan.request.logical_model)  # 按模型独立限流
            profile = current.profile
            adapter = self.factory.get_for(current.provider, current.resolved_model)
            generation = self._generation_params(plan.request, profile)
            thinking = self._thinking_payload(plan.needs, profile)
            schema = self._schema_dict(plan)
            mode = self.structured.attach_schema(profile, schema)
            payload = [m.to_dict() for m in plan.messages]
            if current.degraded:
                payload = self._strip_media(payload)
            try:
                async for ev in adapter.stream(payload, model=current.resolved_model, generation=generation,
                                               json_schema=mode, thinking=thinking, request_id=plan.request.trace_id):
                    if ev.type in (StreamEventType.DELTA, StreamEventType.REASONING_DELTA):
                        if ttft_ms is None:
                            ttft_ms = (self._clock() - started) * 1000
                        if ev.type == StreamEventType.DELTA:
                            has_first_content = True
                            if self.stream_checkpoint_enabled:
                                checkpoint_content = (checkpoint_content + ev.data.get("delta", ""))[-self.stream_checkpoint_max_chars:]
                                now = self._clock()
                                if now - last_checkpoint_flush >= self.stream_checkpoint_flush_interval:
                                    self._save_checkpoint(plan, current, "streaming", checkpoint_content)
                                    last_checkpoint_flush = now
                        yield ev
                    elif ev.type == StreamEventType.USAGE:
                        usage_dict.update(ev.data.get("usage", {}))
                    elif ev.type == StreamEventType.FAILED:
                        raise GatewayError(ErrorCode(ev.data["code"]), "upstream stream failed")
                    elif ev.type == StreamEventType.DONE:
                        usage = self._usage_from_dict(usage_dict)
                        if self.stream_checkpoint_enabled:
                            self._save_checkpoint(plan, current, "success", checkpoint_content)
                        yield StreamEvent.usage(usage.to_dict())
                        yield StreamEvent.done()
                        result = self._stream_result(plan, current, usage, ttft_ms, started, attempts, retries, fallback_from)
                        self._record(plan, result=result, status="ok", provider=profile.provider,
                                     resolved=current.resolved_model, usage=usage, cost=usage.cost(profile.price),
                                     attempts=attempts + 1, retries=retries, fallback_from=fallback_from,
                                     degraded=current.degraded)
                        return
            except Exception as e:  # noqa: BLE001 上游未知异常归一化为 GatewayError，保证统一错误协议
                if not isinstance(e, GatewayError):
                    logger.exception("unexpected stream error request_id=%s", plan.request.trace_id)
                    e = GatewayError(ErrorCode.PROVIDER_ERROR, f"upstream stream error: {e}")
                if has_first_content:
                    # 不变量 2：首内容后不重试、不换模型，只发 failed 终态
                    if self.stream_checkpoint_enabled:
                        self._save_checkpoint(plan, current, "error", checkpoint_content)
                    yield StreamEvent.failed(e.code.value, e.stage.value)
                    self._record(plan, error=e, status="failed", provider=profile.provider,
                                 resolved=current.resolved_model, attempts=attempts + 1, retries=retries,
                                 fallback_from=fallback_from, ttft_ms=ttft_ms)
                    return
                attempts += 1
                decision = self.classifier.classify(e)
                ctx = self._build_ctx(e, decision, fallback_count=fallback_count, has_first_content_delta=False,
                                      thinking_required=plan.needs.thinking in (ThinkingMode.REQUIRED, ThinkingMode.PREFERRED),
                                      pinned=plan.request.pinned, fallback_policy=plan.request.fallback_policy,
                                      reproducible=plan.request.reproducible, deadline_remaining_ms=self._deadline_remaining(plan, started))
                fb = self.fallback_policy.should_fallback(ctx)
                if decision.retryable and attempts < self.backoff.max_attempts:
                    retries += 1
                    await self.backoff.wait(attempts - 1)
                    continue
                if fb.allow and decision.fallbackable and not plan.request.pinned:
                    nxt = current.next_channel()
                    if nxt is not None:
                        fallback_from = f"{current.provider}/{current.resolved_model}"
                        current = nxt
                    else:
                        new = await self.router.fallback(current, exclude_channel=current.channel,
                                                         needs=plan.needs, estimate=plan.estimate)
                        fallback_from = f"{current.provider}/{current.resolved_model}"
                        current = new
                    fallback_count += 1
                    continue
                yield StreamEvent.failed(e.code.value, e.stage.value)
                self._record(plan, error=e, status="failed", provider=profile.provider,
                             resolved=current.resolved_model, attempts=attempts + 1, retries=retries,
                             fallback_from=fallback_from, ttft_ms=ttft_ms)
                return

    # ---------- 结构化校验与有界修复（Repair Loop） ----------

    async def _validate_and_repair(
        self, plan: Plan, adapter: ProviderAdapter, current: ResolvedModel,
        payload: list[dict[str, Any]], resp: ProviderResponse, generation: dict[str, Any],
        thinking: dict[str, Any] | None, started: float, schema: dict[str, Any] | None,
    ) -> GatewayResult:
        if schema is None:
            return self._base_result(plan, current, resp, "ok")
        # 三层校验 + Repair Loop：语法层失败（extract）与结构层失败（validate）统一进入有界修复
        vr: ValidationResult | None = None
        for attempt in range(self.repair_max_attempts + 1):
            try:
                data = self.structured.extract(resp.content)
                vr = self.structured.validate(data, schema)
            except GatewayError as e:
                vr = ValidationResult(ok=False, errors=[e.message])
            if vr.ok:
                status = "ok" if attempt == 0 else "ok_after_repair"
                return self._base_result(plan, current, resp, status)
            if attempt >= self.repair_max_attempts:
                break
            feedback = self.structured.error_feedback(vr.errors)
            repaired_payload = payload + [{"role": "user", "content": feedback}]
            resp = await adapter.chat(repaired_payload, model=current.resolved_model, generation=generation,
                                      json_schema=schema, thinking=thinking)
        raise GatewayError(ErrorCode.SCHEMA_VALIDATION_FAILED, "output failed schema validation after repair",
                           http_status=422, details={"errors": vr.errors})

    def _base_result(self, plan: Plan, current: ResolvedModel, resp: ProviderResponse, validation_status: str) -> GatewayResult:
        return GatewayResult(
            requested_model=plan.request.logical_model,
            resolved_model=current.resolved_model,
            provider=current.profile.provider,
            content=resp.content,
            reasoning=resp.reasoning,
            finish_reason=resp.finish_reason,
            usage=resp.usage,
            validation_status=validation_status,
        )

    def _stream_result(self, plan, current, usage: Usage, ttft_ms, started, attempts, retries, fallback_from) -> GatewayResult:
        return GatewayResult(
            requested_model=plan.request.logical_model,
            resolved_model=current.resolved_model,
            provider=current.profile.provider,
            finish_reason=FinishReason.STOP,
            usage=usage,
            validation_status="ok",
            attempts=attempts + 1, retries=retries, fallback_from=fallback_from,
            degraded=current.degraded,
            latency_ms=(self._clock() - started) * 1000, ttft_ms=ttft_ms,
        )

    # ---------- 辅助 ----------

    @staticmethod
    def _strip_media(payload: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """模态降级：剥离图片/音频/视频 part，仅保留文本（视觉模型不可达时降级到文本模型）。"""
        out: list[dict[str, Any]] = []
        for m in payload:
            content = m.get("content")
            if isinstance(content, list):
                text = [p for p in content if p.get("type", "text") == "text"]
                out.append({**m, "content": text or [{"type": "text", "text": ""}]})
            else:
                out.append(m)
        return out

    def _schema_dict(self, plan: Plan) -> dict[str, Any] | None:
        """有效输出 Schema（请求显式指定优先，否则取 Prompt Bundle 的 output_schema）。"""
        if plan.request.json_schema is not None:
            return plan.request.json_schema
        if plan.rendered is not None:
            return plan.rendered.bundle.output_schema
        return None

    def _generation_params(self, request: GatewayRequest, profile) -> dict[str, Any]:
        gen: dict[str, Any] = {}
        g = profile.generation
        temp = request.temperature if request.temperature is not None else (g.temperature if g else None)
        if temp is not None and (g is None or g.supports_temperature):
            gen["temperature"] = temp
        max_tokens = request.max_tokens if request.max_tokens is not None else (g.max_tokens if g else None)
        if max_tokens is not None:
            gen["max_tokens"] = max_tokens
        return gen

    def _thinking_payload(self, needs: ModelNeeds, profile) -> dict[str, Any] | None:
        if not profile.thinking.supported:
            return None
        if needs.thinking in (ThinkingMode.REQUIRED, ThinkingMode.PREFERRED):
            return {"enabled": True, "budget": needs.thinking_budget or self.thinking_budget_default}
        if needs.thinking == ThinkingMode.FORBIDDEN and profile.thinking.controllable:
            return {"enabled": False}
        return None

    def _check_deadline(self, plan: Plan, started: float) -> None:
        if self._deadline_remaining(plan, started) <= 0:
            raise GatewayError(ErrorCode.DEADLINE_EXCEEDED, "request deadline exceeded", http_status=408)

    def _deadline_remaining(self, plan: Plan, started: float) -> float:
        return plan.deadline_ms - (self._clock() - started) * 1000

    def _build_ctx(self, error: GatewayError, decision: RetryDecision, **kw: Any) -> CallContext:
        return CallContext(
            error_code=error.code,
            stage=decision.stage,
            fallback_max=self.fallback_max,
            **kw,
        )

    def _save_checkpoint(self, plan: Plan, current: ResolvedModel, status: str, content: str) -> None:
        """流式 checkpoint：保存已输出内容与状态（1.3 断线续传的内容级恢复）。"""
        try:
            self.usage.save_checkpoint(
                request_id=plan.request.trace_id,
                model=current.resolved_model,
                status=status,
                content=content,
            )
        except Exception:  # noqa: BLE001 checkpoint 失败不影响主流程
            logger.exception("failed to save stream checkpoint %s", plan.request.trace_id)

    def _usage_from_dict(self, d: dict[str, Any]) -> Usage:
        return Usage(
            input_tokens=int(d.get("input_tokens") or d.get("prompt_tokens") or 0),
            output_tokens=int(d.get("output_tokens") or d.get("completion_tokens") or 0),
            cached_tokens=int(d.get("cached_tokens") or 0),
            reasoning_tokens=int(d.get("reasoning_tokens") or 0),
        )

    def _record(self, plan: Plan, *, result: GatewayResult | None = None, error: GatewayError | None = None,
                status: str, provider: str, resolved: str, usage: Usage | None = None, cost: float = 0.0,
                attempts: int = 1, retries: int = 0, fallback_from: str | None = None,
                ttft_ms: float | None = None, degraded: bool = False) -> None:
        rec = CallRecord(
            trace_id=plan.request.trace_id or uuid.uuid4().hex[:12],
            run_id=plan.request.run_id,
            step_id=plan.request.step_id,
            requested_model=plan.request.logical_model,
            resolved_model=resolved,
            provider=provider,
            prompt_name=plan.rendered.name if plan.rendered else None,
            prompt_version=plan.rendered.version if plan.rendered else None,
            prompt_hash=plan.rendered.hash if plan.rendered else None,
            input_tokens=usage.input_tokens if usage else 0,
            output_tokens=usage.output_tokens if usage else 0,
            reasoning_tokens=usage.reasoning_tokens if usage else 0,
            cost=cost,
            ttft_ms=ttft_ms,
            latency_ms=result.latency_ms if result else 0.0,
            attempts=attempts,
            retries=retries,
            fallback_from=fallback_from,
            finish_reason=result.finish_reason if result else None,
            status=status,
            error_code=error.code.value if error else None,
            rejection_reasons=plan.resolved.rejection_log,
            client_fingerprint=plan.request.client_fingerprint,
            degraded=degraded,
        )
        self.usage.record(rec)
