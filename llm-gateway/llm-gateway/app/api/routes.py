"""FastAPI 路由：客户端只走平台协议 /chat（+ /stream 流式）；上游格式由 providers.kind 决定，客户端无感知。"""
from __future__ import annotations

import json
import logging
import uuid
from typing import Any, AsyncIterator

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse

from ..core.errors import ErrorCode, GatewayError
from ..domain.events import StreamEvent, StreamEventType
from ..domain.messages import GatewayMessage
from ..domain.model_profile import GenerationParams
from ..domain.model_request import FallbackPolicyEnum, GatewayRequest, ModelNeeds, ThinkingMode
from ..domain.run_event import EventType
from ..services.prompts import PromptBundle
from ..services.sse import encode_sse
from .deps import Container
from .schemas import (
    GatewayChatRequest,
    PromptCreateRequest,
    PromptRenderRequest,
    RunCreateRequest,
)

logger = logging.getLogger("llm-gateway")


router = APIRouter()


def _container(request: Request) -> Container:
    return request.app.state.container


def require_api_key(request: Request, x_api_key: str | None = Header(default=None)) -> str:
    """显式鉴权依赖：校验 X-API-Key，返回调用方指纹（用于调用记录中的应用标识）。"""
    return _container(request).auth.authenticate(x_api_key)


def _to_gateway_request(req: GatewayChatRequest | RunCreateRequest, *, stream: bool = False) -> GatewayRequest:
    messages = [
        GatewayMessage(
            role=m.role,
            content=m.content if m.content is not None else "",
            tool_calls=m.tool_calls,
            tool_call_id=m.tool_call_id,
        )
        for m in req.messages
    ]
    needs = None
    if isinstance(req, RunCreateRequest) and req.needs is not None:
        n = req.needs
        needs = ModelNeeds(
            thinking=ThinkingMode(n.thinking),
            thinking_budget=n.thinking_budget,
            max_output_tokens=n.max_output_tokens,
            context_budget=n.context_budget,
            pinned=n.pinned,
            fallback_policy=FallbackPolicyEnum(n.fallback_policy),
            reproducible=n.reproducible,
        )
    return GatewayRequest(
        logical_model=req.logical_model,
        messages=messages,
        prompt_ref=req.prompt_ref.model_dump() if req.prompt_ref else None,
        json_schema=req.json_schema,
        stream=stream or getattr(req, "stream", False),
        temperature=getattr(req, "temperature", None),
        max_tokens=getattr(req, "max_tokens", None),
        thinking=ThinkingMode(getattr(req, "thinking", "auto")),
        thinking_budget=getattr(req, "thinking_budget", None),
        pinned=getattr(req, "pinned", False),
        fallback_policy=FallbackPolicyEnum(getattr(req, "fallback_policy", "auto")),
        reproducible=getattr(req, "reproducible", False),
        idempotency_key=req.idempotency_key,
        trace_id=req.trace_id or uuid.uuid4().hex[:12],
        run_id=getattr(req, "run_id", None),
        step_id=getattr(req, "step_id", None),
        deadline_ms=getattr(req, "deadline_ms", None),
        needs=needs,
    )


def _error_response(e: GatewayError) -> JSONResponse:
    return JSONResponse(status_code=e.http_status, content=e.to_response())


# ---------- 健康 ----------

@router.get("/health")
async def health(request: Request) -> dict[str, Any]:
    container = _container(request)
    return {
        "status": "ok",
        "models": len(container.registry.all()),
        "model_rate_rpm": container.gateway.model_rate_limiter.requests_per_minute if container.gateway.model_rate_limiter else 0.0,
        "metrics": container.usage.metrics(),
    }


@router.post("/health/check/{logical_model}")
async def health_check_model(logical_model: str, request: Request,
                             client: str = Depends(require_api_key)) -> dict[str, Any]:
    """主动探测单模型（new-api 的"测试渠道"语义）：发短请求看上游是否正常。"""
    container = _container(request)
    profile = container.registry.get(logical_model)
    if profile is None:
        raise HTTPException(status_code=404, detail="model not found")
    if container.health is None:
        raise HTTPException(status_code=503, detail="health probe disabled")
    if not container.factory.has(profile):
        return {
            "model": logical_model,
            "healthy": None,
            "reason": "adapter_unavailable: api key not configured (检查 .env 的 api_key_env 对应变量)",
        }
    ok = await container.health.probe_profile(profile)
    return {"model": logical_model, "healthy": ok, "probe": "short_request"}


# ---------- 平台协议（客户端唯一入口） ----------

@router.post("/chat")
async def chat(body: GatewayChatRequest, request: Request,
               client: str = Depends(require_api_key)) -> Any:
    container = _container(request)
    gw_req = _to_gateway_request(body)
    gw_req.client_fingerprint = client
    async with container.limiter:
        try:
            result = await container.gateway.chat(gw_req)
        except GatewayError as e:
            resp = _error_response(e)
            resp.headers["X-Request-ID"] = gw_req.trace_id
            return resp
    resp = JSONResponse(result.to_dict())
    resp.headers["X-Request-ID"] = gw_req.trace_id
    return resp


@router.post("/stream")
async def stream_chat(body: GatewayChatRequest, request: Request,
                      client: str = Depends(require_api_key)) -> StreamingResponse:
    container = _container(request)
    gw_req = _to_gateway_request(body, stream=True)
    gw_req.client_fingerprint = client

    async def gen() -> AsyncIterator[bytes]:
        async with container.limiter:
            try:
                async for ev in container.gateway.stream(gw_req):
                    yield _encode_stream_event(ev)
            except GatewayError as e:
                yield _encode_stream_event(StreamEvent.failed(e.code.value, e.stage.value))
            except Exception as e:  # noqa: BLE001 流内未知异常 → 稳定终态（1.3 错误事件协议），不裸 500
                logger.exception("stream failed request_id=%s: %s", gw_req.trace_id, e)
                yield _encode_stream_event(StreamEvent.failed(ErrorCode.PROVIDER_ERROR.value, "streaming"))

    resp = StreamingResponse(gen(), media_type="text/event-stream")
    resp.headers["X-Request-ID"] = gw_req.trace_id
    return resp


def _encode_stream_event(ev: StreamEvent) -> bytes:
    data = json.dumps({"type": ev.type, "data": ev.data}, ensure_ascii=False)
    return f"event: {ev.type}\ndata: {data}\n\n".encode("utf-8")


# ---------- Run 生命周期（创建 / 订阅 / 控制分离） ----------

@router.post("/runs", status_code=202)
async def create_run(body: RunCreateRequest, request: Request,
                     client: str = Depends(require_api_key)) -> dict[str, Any]:
    container = _container(request)
    gw_req = _to_gateway_request(body, stream=True)
    gw_req.client_fingerprint = client
    run_id = await container.run_manager.start(gw_req)
    return {"run_id": run_id}


@router.get("/runs/{run_id}/events")
async def subscribe_run(run_id: str, request: Request,
                        last_event_id: str | None = Header(default=None),
                        client: str = Depends(require_api_key)) -> StreamingResponse:
    container = _container(request)
    last_seq = int(last_event_id) if last_event_id and last_event_id.isdigit() else -1

    async def gen() -> AsyncIterator[bytes]:
        state = container.runs.get_state(run_id)
        if state is None:
            yield encode_sse(__terminal_event(run_id, EventType.RUN_FAILED, {"code": "unknown_run"}))
            return
        try:
            async for event in container.runs.subscribe(run_id, last_seq):
                yield encode_sse(event)
        finally:
            pass

    return StreamingResponse(gen(), media_type="text/event-stream")


def __terminal_event(run_id: str, type: str, data: dict[str, Any]) -> Any:
    from ..domain.run_event import RunEvent
    return RunEvent(run_id=run_id, seq=0, type=type, data=data)


@router.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: str, request: Request,
                     client: str = Depends(require_api_key)) -> dict[str, Any]:
    container = _container(request)
    ok = await container.runs.cancel(run_id)
    if not ok:
        state = container.runs.get_state(run_id)
        if state is None:
            raise HTTPException(status_code=404, detail="run not found")
    return {"run_id": run_id, "cancelling": ok}


# ---------- 流式 checkpoint（1.3 断线续传的内容级恢复） ----------

@router.get("/streams/{request_id}/checkpoint")
async def stream_checkpoint(request_id: str, request: Request,
                            client: str = Depends(require_api_key)) -> dict[str, Any]:
    container = _container(request)
    checkpoint = container.usage.get_checkpoint(request_id)
    if checkpoint is None:
        raise HTTPException(status_code=404, detail="checkpoint not found")
    return checkpoint


# ---------- 管理（前端：用量计费 / 网关日志 / 多应用密钥） ----------

@router.get("/admin/api_keys")
async def admin_api_keys(request: Request,
                         client: str = Depends(require_api_key)) -> dict[str, Any]:
    """配置的 x-api-key 列表（前端多应用模拟用）。"""
    container = _container(request)
    return {"api_keys": list(container.settings.api_keys)}


@router.get("/admin/usage/summary")
async def admin_usage_summary(request: Request, group_by: str = Query(default="client", pattern="^(client|channel)$"),
                              client: str = Depends(require_api_key)) -> dict[str, Any]:
    """用量计费统计：按 x-api-key（client）或按上游渠道+模型（channel）。"""
    container = _container(request)
    if group_by == "client":
        data = container.usage.summary_by_client()
    else:
        data = container.usage.summary_by_channel()
    return {"group_by": group_by, "data": data}


@router.get("/admin/logs")
async def admin_logs(request: Request, limit: int = Query(default=100, ge=1, le=1000),
                     client: str = Depends(require_api_key)) -> dict[str, Any]:
    """网关日志：每条请求的调用方/时间/模型/降级/延迟/成本/状态。"""
    container = _container(request)
    return {"logs": container.usage.recent(limit)}


# ---------- 查询 / 管理 ----------

@router.get("/trace")
async def trace(trace_id: str, request: Request,
                client: str = Depends(require_api_key)) -> dict[str, Any]:
    container = _container(request)
    return {"trace_id": trace_id, "calls": container.usage.query_trace(trace_id)}


@router.get("/models")
async def list_models(request: Request,
                      client: str = Depends(require_api_key)) -> dict[str, Any]:
    container = _container(request)
    return {"models": [
        {
            "logical_model": p.logical_model,
            "provider": p.provider,
            "upstream_model": p.upstream_model,
            "input_modalities": sorted(m.value for m in p.input_modalities),
            "output_modalities": sorted(m.value for m in p.output_modalities),
            "max_input_tokens": p.context.max_input_tokens,
            "max_output_tokens": p.context.max_output_tokens,
            "thinking_supported": p.thinking.supported,
            "capabilities": sorted(c.value for c in p.capabilities),
            "healthy": container.health.is_healthy(p) if container.health else None,
        }
        for p in container.registry.all()
    ]}


@router.get("/prompts")
async def list_prompts(request: Request,
                       client: str = Depends(require_api_key)) -> dict[str, Any]:
    container = _container(request)
    return {"prompts": container.prompt_repo.list()}


@router.post("/prompts", status_code=201)
async def create_prompt(body: PromptCreateRequest, request: Request,
                        client: str = Depends(require_api_key)) -> dict[str, Any]:
    container = _container(request)
    bundle = PromptBundle(
        name=body.name,
        version=body.version or "",
        system_template=body.system_template,
        input_schema=body.input_schema,
        output_schema=body.output_schema,
        few_shot=body.few_shot,
        tool_defs=body.tool_defs,
        generation=GenerationParams(**body.generation) if body.generation else None,
        context_budget=body.context_budget,
        changelog=body.changelog,
        status=body.status,
    )
    saved = container.prompt_repo.create_version(bundle, activate=body.activate)
    container.prompts.registry.register(saved)  # 立即对渲染/网关生效
    return {"name": saved.name, "version": saved.version, "status": saved.status}


@router.get("/prompts/{name}")
async def get_prompt(name: str, request: Request, version: str | None = None,
                     client: str = Depends(require_api_key)) -> dict[str, Any]:
    container = _container(request)
    bundle = container.prompt_repo.get(name, version)
    if bundle is None:
        raise HTTPException(status_code=404, detail=f"prompt {name}@{version or 'active'} not found")
    return bundle.to_dict()


@router.post("/prompts/{name}/render")
async def render_prompt(name: str, body: PromptRenderRequest, request: Request,
                        client: str = Depends(require_api_key)) -> dict[str, Any]:
    container = _container(request)
    try:
        rendered = container.prompts.render(name, body.version, body.variables)
    except GatewayError as e:
        return _error_response(e)
    return {
        "name": rendered.name,
        "version": rendered.version,
        "hash": rendered.hash,
        "content": rendered.system_prompt,
    }
