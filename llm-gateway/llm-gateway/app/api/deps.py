"""依赖组装：Container 聚合所有服务，供 routes 使用（main.py 构建）。"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from typing import Any

logger = logging.getLogger("llm-gateway")

from ..config import Settings, load_model_profiles, load_yaml, resolve_provider_api_key
from ..core.auth import AuthService
from ..core.circuit_breaker import CircuitBreaker
from ..core.errors import ErrorClassifier
from ..core.ratelimit import ModelRateLimiter, RateLimiter
from ..domain.model_profile import ModelProfile
from ..services.adapters import AnthropicAdapter, FakeAdapter, OpenAICompatibleAdapter, OpenAIResponsesAdapter, ProviderFactory
from ..services.context import ContextPlanner
from ..services.fallback import FallbackPolicy
from ..services.gateway import BackoffPolicy, GatewayService
from ..services.health import HealthChecker
from ..services.prompts import PromptBundle, PromptBundleRegistry, PromptRepository, PromptService
from ..services.registry import ModelRegistry
from ..services.router import ModelRouter
from ..services.runs import RunManager, RunStore
from ..services.sse import encode_sse
from ..services.structured import StructuredOutputService
from ..services.upstream import AnthropicClient, OpenAICompatibleClient, OpenAIResponsesClient
from ..services.usage import UsageRepository, UsageService


@dataclass
class Container:
    settings: Settings
    auth: AuthService
    limiter: RateLimiter
    registry: ModelRegistry
    router: ModelRouter
    prompts: PromptService
    prompt_repo: PromptRepository
    structured: StructuredOutputService
    planner: ContextPlanner
    factory: ProviderFactory
    usage: UsageService
    gateway: GatewayService
    runs: RunStore
    run_manager: RunManager
    breakers: dict[str, CircuitBreaker] = field(default_factory=dict)
    health: HealthChecker | None = None


def _make_health(factory: ProviderFactory, settings: Settings) -> HealthChecker | None:
    if not settings.health_probe_enabled:
        return None
    return HealthChecker(factory, interval=settings.health_probe_interval, timeout=settings.health_probe_timeout)


def build_factory(providers_cfg: dict[str, Any], profiles: list[ModelProfile], settings: Settings) -> ProviderFactory:
    """工厂（上游格式兼容强制要求）：
    kind: fake → FakeAdapter；kind: anthropic → AnthropicAdapter；默认（openai）→ OpenAICompatibleAdapter。
    无密钥的 provider 不注册（→ adapter_unavailable 不可路由）。"""
    factory = ProviderFactory()
    for profile in profiles:
        # 多路由：一个逻辑模型的每个通道（provider/upstream）各注册一个 Adapter
        for ch in profile.channels:
            cfg = providers_cfg.get(ch.provider, {})
            kind = cfg.get("kind", "openai")
            ch_profile = replace(profile, provider=ch.provider, upstream_model=ch.upstream_model)
            if kind == "fake" or ch.provider == "fake":
                behavior = None
                if profile.logical_model == "demo-slow":
                    behavior = {
                        "delay": 0.2,
                        "part_delay": 0.2,
                        "stream_parts": ["这是一段较慢的流式输出，", "给你足够时间", "点击“取消”按钮", "验证 Streaming 的中途停止。"],
                    }
                factory.register(ch_profile, FakeAdapter(ch_profile, behavior=behavior))
                continue
            api_key = resolve_provider_api_key(cfg)
            if not api_key:
                logger.warning(
                    "⚠ 模型 %s 的通道 %s/%s 未注册：provider=%s 的密钥未配置（检查 .env 中 %s）",
                    profile.logical_model, ch.provider, ch.upstream_model,
                    ch.provider, cfg.get("api_key_env", "api_key"),
                )
                continue
            if kind == "anthropic":
                client = AnthropicClient(
                    base_url=cfg.get("base_url", "https://api.anthropic.com"),
                    api_key=api_key,
                )
                factory.register(ch_profile, AnthropicAdapter(ch_profile, client))
                continue
            if kind == "responses":
                client = OpenAIResponsesClient(base_url=cfg["base_url"], api_key=api_key)
                factory.register(ch_profile, OpenAIResponsesAdapter(ch_profile, client))
                continue
            client = OpenAICompatibleClient(base_url=cfg["base_url"], api_key=api_key)
            factory.register(ch_profile, OpenAICompatibleAdapter(ch_profile, client))
    return factory


def build_container(
    settings: Settings | None = None,
    profiles: list[ModelProfile] | None = None,
    prompts: list[PromptBundle] | None = None,
    adapter_overrides: dict[tuple[str, str], Any] | None = None,
    backoff: BackoffPolicy | None = None,
) -> Container:
    settings = settings or Settings()
    if profiles is None:
        profiles = load_model_profiles(settings.models_yaml)
    yaml_data = load_yaml(settings.models_yaml) if settings.models_yaml else {}

    breakers: dict[str, CircuitBreaker] = {}
    for p in profiles:
        breakers.setdefault(p.provider, CircuitBreaker())

    planner = ContextPlanner()
    factory = build_factory(yaml_data.get("providers", {}), profiles, settings)
    if adapter_overrides:
        for key, adapter in adapter_overrides.items():
            # key = (provider, upstream_model) → 重新注册
            for profile in profiles:
                if (profile.provider, profile.upstream_model) == key:
                    factory.register(profile, adapter)
    registry = ModelRegistry(
        profiles, breakers=breakers, planner=planner,
        channel_available=factory.has_channel,
        channel_health=health.is_channel if (health := _make_health(factory, settings)) else None,
    )
    router = ModelRouter(registry)
    prompt_registry = PromptBundleRegistry()
    for b in prompts or []:
        prompt_registry.register(b)
    for b in [PromptBundle.from_dict(d) for d in yaml_data.get("prompts", [])]:
        prompt_registry.register(b)
    prompt_repo = PromptRepository(settings.sqlite_path)
    for b in prompt_repo.load_all():  # 持久化的 Prompt 覆盖同名种子
        prompt_registry.register(b)
    prompt_service = PromptService(prompt_registry)

    usage = UsageService(UsageRepository(settings.sqlite_path))
    classifier = ErrorClassifier()
    fallback_policy = FallbackPolicy()
    if backoff is None:
        backoff = BackoffPolicy(
            base=settings.retry_base,
            cap=settings.retry_max_delay,
            jitter=settings.retry_jitter,
            max_attempts=settings.retry_max_attempts,
        )
    structured = StructuredOutputService()
    gateway = GatewayService(
        registry=registry, router=router, prompts=prompt_service, structured=structured,
        planner=planner, factory=factory, usage=usage, classifier=classifier,
        fallback_policy=fallback_policy, backoff=backoff,
        repair_max_attempts=settings.repair_max_attempts, fallback_max=settings.fallback_max,
        deadline_default_ms=settings.deadline_default_ms, cost_budget=settings.cost_budget,
        thinking_budget_default=settings.thinking_budget_default,
        stream_checkpoint_enabled=settings.stream_checkpoint_enabled,
        stream_checkpoint_flush_interval=settings.stream_checkpoint_flush_interval,
        stream_checkpoint_max_chars=settings.stream_checkpoint_max_chars,
        model_rate_limiter=ModelRateLimiter(settings.model_rate_rpm, settings.model_rate_burst),
    )
    auth = AuthService(settings.api_keys, enabled=settings.auth_enabled)
    limiter = RateLimiter(settings.max_concurrency, settings.max_qps)
    runs = RunStore()
    run_manager = RunManager(runs, gateway)
    return Container(
        settings=settings, auth=auth, limiter=limiter, registry=registry, router=router,
        prompts=prompt_service, prompt_repo=prompt_repo, structured=structured, planner=planner,
        factory=factory, usage=usage, gateway=gateway, runs=runs, run_manager=run_manager,
        breakers=breakers, health=health,
    )
