"""测试基座：可控的模型档案 + FakeAdapter + 无延迟退避 + 独立容器/应用。"""
from __future__ import annotations

import asyncio
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.deps import build_container
from app.config import Settings
from app.domain.capabilities import Capability
from app.domain.modality import Modality
from app.domain.model_profile import ContextSpec, ModelProfile, ThinkingConfig
from app.main import create_app
from app.services.adapters import FakeAdapter
from app.services.gateway import BackoffPolicy


async def _noop_sleep(_delay: float) -> None:
    return None


def make_profiles() -> list[ModelProfile]:
    return [
        ModelProfile(
            logical_model="fast-chat", provider="fake", upstream_model="fast-chat",
            input_modalities=frozenset({Modality.TEXT}), output_modalities=frozenset({Modality.TEXT}),
            context=ContextSpec(max_input_tokens=32000, max_output_tokens=4096, recommended_headroom=1024),
            capabilities=frozenset({Capability.STREAMING, Capability.STRUCTURED_OUTPUT, Capability.TOOL_CALLING}),
            priority=10, price={"input": 0.001, "output": 0.002},
        ),
        ModelProfile(
            logical_model="vision", provider="fake", upstream_model="vision",
            input_modalities=frozenset({Modality.TEXT, Modality.IMAGE}), output_modalities=frozenset({Modality.TEXT}),
            context=ContextSpec(max_input_tokens=128000, max_output_tokens=8192, recommended_headroom=2048),
            capabilities=frozenset({Capability.STREAMING, Capability.STRUCTURED_OUTPUT}),
            priority=8, price={"input": 0.005, "output": 0.015},
        ),
        ModelProfile(
            logical_model="reasoner", provider="fake", upstream_model="reasoner",
            input_modalities=frozenset({Modality.TEXT}), output_modalities=frozenset({Modality.TEXT}),
            context=ContextSpec(max_input_tokens=60000, max_output_tokens=32768, recommended_headroom=1024),
            thinking=ThinkingConfig(supported=True, controllable=True, default_enabled=True,
                                    budget_range=(1024, 8192), reasoning_streaming=True),
            capabilities=frozenset({Capability.STREAMING}),
            priority=5, price={"input": 0.0004, "output": 0.0016, "reasoning": 0.0008},
        ),
        ModelProfile(
            logical_model="tiny", provider="fake", upstream_model="tiny",
            input_modalities=frozenset({Modality.TEXT}), output_modalities=frozenset({Modality.TEXT}),
            context=ContextSpec(max_input_tokens=1000, max_output_tokens=256, recommended_headroom=0),
            capabilities=frozenset({Capability.STREAMING}),
            priority=1,
        ),
    ]


def make_settings(**kw: Any) -> Settings:
    defaults: dict[str, Any] = dict(
        auth_enabled=True, api_keys=["test-key"], models_yaml="",
        sqlite_path=":memory:", retry_max_attempts=3, retry_base=0.01,
        retry_max_delay=0.05, retry_jitter=0.0, repair_max_attempts=2,
        fallback_max=1, deadline_default_ms=5000.0,
    )
    defaults.update(kw)
    return Settings(**defaults)


def make_backoff() -> BackoffPolicy:
    return BackoffPolicy(max_attempts=3, base=0.001, cap=0.005, jitter=0.0, sleep=_noop_sleep)


def make_adapters(profiles: list[ModelProfile]) -> dict[tuple[str, str], FakeAdapter]:
    return {(p.provider, p.upstream_model): FakeAdapter(p) for p in profiles}


@pytest.fixture
def profiles() -> list[ModelProfile]:
    return make_profiles()


@pytest.fixture
def adapters(profiles: list[ModelProfile]) -> dict[tuple[str, str], FakeAdapter]:
    return make_adapters(profiles)


def get_adapter(adapters: dict[tuple[str, str], FakeAdapter], name: str) -> FakeAdapter:
    return adapters[("fake", name)]


@pytest.fixture
def container(profiles: list[ModelProfile], adapters: dict[tuple[str, str], FakeAdapter]):
    return build_container(
        settings=make_settings(),
        profiles=profiles,
        adapter_overrides=adapters,
        backoff=make_backoff(),
    )


@pytest.fixture
def client(profiles: list[ModelProfile], adapters: dict[tuple[str, str], FakeAdapter]) -> TestClient:
    app = create_app(
        settings=make_settings(),
        profiles=profiles,
        adapter_overrides=adapters,
        backoff=make_backoff(),
    )
    return TestClient(app)
