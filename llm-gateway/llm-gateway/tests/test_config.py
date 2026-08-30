"""配置加载：环境变量/.env 读取供应商密钥；LLM_GATEWAY_ 前缀设置。"""
from __future__ import annotations

import os

from app.config import Settings, resolve_provider_api_key


def _clear_gateway_env(monkeypatch):
    for k in [k for k in os.environ if k.startswith("LLM_GATEWAY_")]:
        monkeypatch.delenv(k, raising=False)


def test_resolve_api_key_from_env(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    assert resolve_provider_api_key({"api_key_env": "DEEPSEEK_API_KEY"}) == "sk-test"


def test_resolve_api_key_direct_field():
    assert resolve_provider_api_key({"api_key": "direct-key"}) == "direct-key"


def test_resolve_api_key_missing():
    assert resolve_provider_api_key({"api_key_env": "NOT_SET_VAR_XYZ"}) is None


def test_settings_defaults(monkeypatch):
    _clear_gateway_env(monkeypatch)
    s = Settings()
    assert s.api_keys == ["dev-key", "app-a", "app-b"]  # 多应用模拟
    assert s.health_probe_enabled is True
    assert s.retry_max_attempts == 3


def test_settings_env_prefix(monkeypatch):
    _clear_gateway_env(monkeypatch)
    monkeypatch.setenv("LLM_GATEWAY_API_KEYS", '["env-key"]')
    monkeypatch.setenv("LLM_GATEWAY_RETRY_MAX_ATTEMPTS", "5")
    s = Settings()
    assert s.api_keys == ["env-key"]
    assert s.retry_max_attempts == 5


def test_provider_env_vars_do_not_break_settings(monkeypatch):
    """回归：.env 里 DEEPSEEK_API_KEY 等供应商密钥不得触发 Settings extra_forbidden。"""
    _clear_gateway_env(monkeypatch)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-deepseek")
    monkeypatch.setenv("ZHIPU_API_KEY", "zhipu.key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant")
    s = Settings()  # 不应抛 ValidationError
    assert s.api_keys == ["dev-key", "app-a", "app-b"]
