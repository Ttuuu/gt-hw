"""配置：YAML + 环境变量/.env（pydantic-settings）。Provider、模型档案、重试参数、价格外置于 YAML。"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic_settings import BaseSettings

from .domain.model_profile import ModelProfile

# 启动时加载 .env（若存在），供 resolve_provider_api_key 读取供应商密钥。
# 同时探测 CWD 与项目根两个位置，避免因启动目录不同而漏加载。
try:
    from dotenv import load_dotenv

    load_dotenv()  # 当前工作目录
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")  # 项目根（llm-gateway/.env）
except ImportError:  # dotenv 随 pydantic-settings 安装，此处兜底
    pass


class Settings(BaseSettings):
    # 注意：不声明 env_file——pydantic-settings 会把 .env 里所有键当字段校验（extra=forbid 会拒绝
    # DEEPSEEK_API_KEY 等非网关字段）。改为 load_dotenv() 灌入 os.environ：
    #   供应商密钥 → resolve_provider_api_key 读 os.environ（不匹配字段，被忽略）
    #   LLM_GATEWAY_* → env 源按前缀读取
    model_config = {"env_prefix": "LLM_GATEWAY_"}

    auth_enabled: bool = True
    api_keys: list[str] = ["dev-key", "app-a", "app-b"]  # 多应用模拟：前端按 key 切换

    models_yaml: str = "gateway.example.yaml"

    sqlite_path: str = ":memory:"

    max_concurrency: int = 16
    max_qps: float = 100.0
    # 按模型独立限流（0=禁用；超限返回 429）
    model_rate_rpm: float = 0.0
    model_rate_burst: float = 10.0

    retry_max_attempts: int = 3
    retry_base: float = 0.5
    retry_max_delay: float = 8.0
    retry_jitter: float = 0.2

    repair_max_attempts: int = 2
    fallback_max: int = 1

    deadline_default_ms: float = 120_000.0
    cost_budget: float | None = None  # 单请求成本预算（美元），None=不限制

    thinking_budget_default: int = 2048

    # 主动健康探测（new-api 风格：向上游发短请求）
    health_probe_enabled: bool = True
    health_probe_interval: float = 30.0
    health_probe_timeout: float = 5.0

    # 流式 checkpoint（1.3 断线续传的内容级恢复；默认关闭，避免未经评估就保存正文）
    stream_checkpoint_enabled: bool = False
    stream_checkpoint_flush_interval: float = 1.0
    stream_checkpoint_max_chars: int = 200_000


def load_yaml(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if not p.exists():
        return {}
    with p.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_model_profiles(yaml_path: str | Path) -> list[ModelProfile]:
    data = load_yaml(yaml_path)
    return [ModelProfile.from_dict(m) for m in data.get("models", [])]


def resolve_provider_api_key(provider_cfg: dict[str, Any]) -> str | None:
    env = provider_cfg.get("api_key_env")
    return os.environ.get(env) if env else provider_cfg.get("api_key")
