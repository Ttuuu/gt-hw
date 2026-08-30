"""应用工厂 + 生命周期（健康探测循环）+ 依赖组装（PPT6 第十一节 Mini LLM Gateway 结构）。"""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from typing import Any

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .api.deps import build_container
from .api.routes import router
from .config import Settings
from .core.errors import GatewayError


@asynccontextmanager
async def _lifespan(app: FastAPI):
    container = app.state.container
    task = None
    if container.health is not None:
        # 启动时立即探测一轮，再进入周期循环（new-api 风格主动健康检查）
        await container.health.probe_all()
        task = asyncio.create_task(container.health.run_forever())
    try:
        yield
    finally:
        if task is not None:
            task.cancel()


def create_app(settings: Settings | None = None, **container_kwargs: Any) -> FastAPI:
    app = FastAPI(title="LLM Gateway", version="0.1.0", lifespan=_lifespan)
    container = build_container(settings=settings, **container_kwargs)
    app.state.container = container
    app.include_router(router)

    # 前端控制台（/ui）
    static_dir = Path(__file__).resolve().parent / "static"
    if static_dir.exists():
        app.mount("/ui", StaticFiles(directory=str(static_dir), html=True), name="ui")

    @app.get("/", include_in_schema=False)
    async def index() -> RedirectResponse:
        return RedirectResponse("/ui/")

    @app.exception_handler(GatewayError)
    async def gateway_error_handler(request: Request, exc: GatewayError) -> JSONResponse:
        headers = {"Retry-After": "1"} if exc.http_status == 429 else None
        return JSONResponse(status_code=exc.http_status, content=exc.to_response(), headers=headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        """请求体解析失败（Content-Type 不是 JSON / JSON 被包成字符串等）→ OpenAI 兼容错误形状。
        errors 里可能含 bytes 等不可序列化值，先做 JSON-safe 清洗，避免 422 变 500。"""
        errors = _json_safe(exc.errors())
        loc = errors[0].get("loc", []) if errors else []
        return JSONResponse(status_code=422, content={
            "error": {
                "message": (
                    "Invalid request: 请求体必须是 JSON 对象。"
                    "检查 curl 是否带 -H 'Content-Type: application/json'，且 JSON 未被包成字符串"
                ),
                "type": "invalid_request_error",
                "param": ".".join(str(x) for x in loc[1:]) or None,
                "code": "validation_error",
                "details": errors,
            }
        })

    return app


def _json_safe(v: Any) -> Any:
    """递归清洗为可 JSON 序列化的值（bytes → repr，dict/list 递归）。"""
    if isinstance(v, bytes):
        return repr(v)
    if isinstance(v, dict):
        return {str(k): _json_safe(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_json_safe(x) for x in v]
    try:
        json.dumps(v)
        return v
    except (TypeError, ValueError):
        return repr(v)


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, reload=False)
