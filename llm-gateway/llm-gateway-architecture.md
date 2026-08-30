# LLM Gateway Python 实现架构设计

> 依据：`5-LLM Gateway 大模型网关.pdf`（1.6 原型）+ `6-阶段一：LLM 统一模型调用服务.pdf`（1.7 工程化）
> 设计目标：把 PPT 里的"可治理边界"落地为可部署服务，满足 1.6 的三条不变量与 1.7 的职责边界。
> 本版扩展：将**模型模态（文本/图像/音频/视频）、最大上下文长度、思考能力（thinking）**纳入模型注册与能力路由，
> 使路由从"按名称挑模型"升级为"按需求匹配模型"（PPT6 Q3 的完整版）。

---

## 〇、模型注册的完整视图：一个模型要登记什么

```
ModelProfile（每个逻辑模型的注册档案）
├── identity       logical_model · provider · upstream_model
├── modality       input_modalities {text,image,audio,video}
│                  output_modalities {text,audio,video}
├── context        max_input_tokens · max_output_tokens（窗口）
│                  recommended_headroom（推荐预留余量）
├── thinking       supported · controllable · default_enabled
│                  budget_range(min,max) · reasoning_streaming
├── capability     {streaming, structured_output, tool_calling, ...}
├── economics      pricing(input/output/reasoning) · priority · status(健康)
```

**三维区分**（避免把不同维度混在一个枚举里）：

| 维度 | 含义 | 示例 |
|---|---|---|
| `Capability` 功能能力 | 协议层面的能力 | streaming / structured_output / tool_calling |
| `Modality` 模态 | 输入/输出的媒体类型 | text / image / audio / video |
| `Thinking` 思考 | 是否支持/可控制推理链 | deepseek-reasoner 支持、可控、可流式输出推理 |

三者共同决定"这个模型能不能服务这个请求"。路由 = 三维过滤 + 经济/健康排序。

---

## 一、总体分层

```
┌───────────────────────────────────────────────────────────────┐
│ API Layer（对外协议在此终止，内部领域模型从这里开始）          │
│   routes.py: /v1/chat/completions(OpenAI兼容) /chat /stream    │
│              /trace /prompts /models /admin                    │
│              schemas.py (Pydantic，含模态/上下文/思考声明)     │
├───────────────────────────────────────────────────────────────┤
│ Core（横切关注）                                               │
│   auth.py(密钥) · ratelimit.py(并发+QPS) · circuit_breaker.py  │
│   errors.py(统一错误码 + 分阶段错误分类)                       │
├───────────────────────────────────────────────────────────────┤
│ Domain（内部领域模型，供应商无关）                             │
│   messages.py · result.py · events.py · modality.py            │
│   model_profile.py(Profile/ContextSpec/ThinkingConfig)         │
│   model_request.py(ModelNeeds：需求声明)                       │
├───────────────────────────────────────────────────────────────┤
│ Services（业务编排）                                           │
│   gateway.py(门面) · registry.py(模型注册表+过滤链)            │
│   router.py(路由) · context.py(Token估算+上下文规划)           │
│   prompts.py(Prompt包) · structured.py(双层校验)               │
│   executor.py(普通/流式执行器，含思考阶段)                     │
│   usage.py(用量账本)                                           │
├───────────────────────────────────────────────────────────────┤
│ Infra / Upstream（供应商边界）                                 │
│   adapters.py(Provider Adapter，含模态序列化)                  │
│   upstream.py(OpenAI兼容客户端) · tokenizers.py(按供应商分词)  │
│   config.py(YAML+env) · repository(sqlite)                     │
└───────────────────────────────────────────────────────────────┘
```

目录结构（对照 PPT6 第十三节 Mini LLM Gateway 扩展）：

```
llm-gateway/
├── app/
│   ├── api/
│   │   ├── routes.py        # Chat(OpenAI兼容) / Responses / Run(创建·订阅·取消) / Prompt / Model / Trace / 管理接口
│   │   └── deps.py          # FastAPI 依赖注入组装
│   ├── core/
│   │   ├── errors.py        # GatewayError 体系 + 错误码 + ErrorClassifier
│   │   ├── auth.py          # API Key 鉴权
│   │   ├── ratelimit.py     # 并发信号量 + 滑动窗口 QPS
│   │   └── circuit_breaker.py
│   ├── domain/
│   │   ├── messages.py      # GatewayMessage（含多模态 content parts）
│   │   ├── result.py        # GatewayResult / Usage / FinishReason
│   │   ├── events.py        # reasoning_delta / delta / tool_call / usage / done / failed
│   │   ├── run_event.py     # RunEvent：schema_version/run_id+seq/type/created_at/data（8+2 类型）
│   │   ├── modality.py      # Modality 枚举
│   │   ├── model_profile.py # ModelProfile / ContextSpec / ThinkingConfig
│   │   └── model_request.py # ModelNeeds：模态/上下文/思考/能力需求声明
│   ├── services/
│   │   ├── gateway.py       # GatewayService：调用编排、重试、流式、结构化修复
│   │   ├── registry.py      # ModelRegistry：注册表 + 三维过滤链（拒绝原因记录）
│   │   ├── router.py        # ModelRouter：候选排序（头寸/成本/健康）、fallback
│   │   ├── fallback.py      # FallbackPolicy：fallback 禁令决策表 + CallContext 判定
│   │   ├── context.py       # TokenEstimator(策略) + ContextPlanner(上下文规划/裁剪)
│   │   ├── runs.py          # RunStore/RunManager：创建/订阅/取消分离 + 取消状态机 + 事件重放
│   │   ├── sse.py           # SSEEncoder：encode_sse/encode_heartbeat 纯函数 + 测试矩阵
│   │   ├── prompts.py       # PromptService + PromptBundleRegistry
│   │   ├── structured.py    # StructuredOutputService
│   │   ├── executor.py      # Executor + NormalExecutor / StreamingExecutor（含思考阶段）
│   │   ├── adapters.py      # ProviderAdapter(ABC) + OpenAICompatibleAdapter + FakeAdapter
│   │   ├── upstream.py      # OpenAICompatibleClient（关闭 SDK 隐式重试）
│   │   └── usage.py         # UsageService + UsageRepository（SQLite）
│   ├── config.py            # Settings：YAML + 环境变量（pydantic-settings）
│   ├── schemas.py           # 对外 API Pydantic 模型（OpenAI Compatible + 扩展声明）
│   └── main.py              # 应用工厂 + 生命周期 + 依赖组装
├── tests/                   # MockTransport 驱动测试（含模态/上下文/思考过滤测试）
├── gateway.example.yaml
├── pyproject.toml
├── Dockerfile
└── docker-compose.yml
```

---

## 二、核心类与主要方法

### 2.1 API 层

| 类 / 函数 | 主要方法 | 功能 |
|---|---|---|
| `schemas.ChatCompletionRequest` | — | OpenAI Compatible 请求模型（`model/messages/stream/response_format/temperature`），入口校验 |
| `schemas.ChatCompletionResponse` | — | OpenAI Compatible 响应（含 `requested_model/resolved_model`、可选 `reasoning` 字段） |
| `schemas.GatewayChatRequest` | — | 平台协议：`logical_model` + `prompt_ref(name,version,vars)` + `messages` + `json_schema` + **`needs: ModelNeeds`**（模态/上下文/思考声明）+ `idempotency_key` + 追踪字段 |
| `routes.Router` | `chat()`, `stream()`, `trace()`, `prompts()`, `models()`, `admin()` | FastAPI 路由：普通/SSE/Prompt 管理/**模型档案查询**/健康检查 |
| `routes` | `_normalize_request()` | **请求规范化**：外部 OpenAI 兼容请求 → 内部领域模型；**从消息 content 推断模态需求**（含 image/audio 部分 → 声明 IMAGE/AUDIO 输入） |
| `routes` | `_translate_response()` | 内部领域结果 → OpenAI Compatible 响应，保留 `requested_model/resolved_model` |

### 2.2 Core 层

| 类 | 主要方法 | 功能 |
|---|---|---|
| `errors.GatewayError` | `to_response()` | 统一错误基类 + 稳定错误码（`unknown_model` / `unknown_prompt_template` / `missing_prompt_variable` / `schema_validation_failed` / **`no_compatible_model` / `context_overflow` / `thinking_timeout`**） |
| `errors.ErrorClassifier` | `classify(error, stage) -> RetryDecision` | 按阶段判定可否重试（见 2.6 错误表，新增 CONTEXT/THINKING 阶段） |
| `auth.AuthService` | `authenticate(key)`, `fingerprint(key)` | API Key 校验；只保留短指纹，不存消息正文 |
| `ratelimit.RateLimiter` | `acquire()`, `release()`, `check_qps()` | 并发限制优先于 QPS；多副本需共享状态 |
| `circuit_breaker.CircuitBreaker` | `call()`, `record_success()`, `record_failure()`, `state()` | 每 Provider 熔断；OPEN 时路由跳过 |

### 2.3 Domain 层（内部领域模型）

| 类 | 主要方法 / 字段 | 功能 |
|---|---|---|
| `modality.Modality` | `TEXT / IMAGE / AUDIO / VIDEO` | 模态枚举；`GatewayMessage` 的 content 支持多模态 parts（`text_part / image_part(base64/url) / audio_part / video_part`） |
| `model_profile.ContextSpec` | `max_input_tokens`, `max_output_tokens`, `recommended_headroom` | 上下文窗口；headroom 用于防溢出预留 |
| `model_profile.ThinkingConfig` | `supported`, `controllable`, `default_enabled`, `budget_range(min,max)`, `reasoning_streaming` | 思考能力档案；`controllable` 表示请求方可开启/关闭/设预算 |
| `model_profile.ModelProfile` | `register_fields()` | 模型注册档案：身份 + 模态 + 上下文 + 思考 + 功能能力 + 定价/优先级/健康 |
| `model_request.ModelNeeds` | `from_request()`, `infer_from_messages()` | **需求声明**：模态 / 思考 / 上下文 / 能力 + **fallback 约束**：`pinned`(固定模型) / `fallback_policy: AUTO\|NONE\|SAME_TIER` / `reproducible`(Eval 回放) / `compliance_tags`(数据驻留、模型白名单) / `max_output_tokens` / `context_budget`(来自 PromptBundle) / `deadline` |
| `model_request.CallContext` | `snapshot()` | **调用上下文**（fallback 决策输入）：流状态(`has_first_output_delta`) / 工具是否已执行 / 响应是否已提交下游 / 剩余 deadline / 剩余成本预算 / 内容拒答标志 / 当前错误阶段 / 已用 fallback 次数 |
| `messages.GatewayMessage` | `content_parts()`, `estimated_tokens()` | 领域消息，支持多模态 parts；提供估算接口供 TokenEstimator 使用 |
| `result.GatewayResult` | `requested_model/resolved_model/content/reasoning/usage/finish_reason/validation_status/attempts/cost/latency` | 统一结果；`reasoning` 与 `content` 分离存放（思考链不进业务内容） |
| `result.Usage` | `input/output/cached/reasoning` tokens + 成本 | `reasoning` 单列：推理 token 定价常与内容不同，成本须分项 |
| `events.StreamEvent` | `reasoning_delta / delta / tool_call / usage / done / failed` | 内部事件序列，对外统一为 SSE；思考模型先发 `reasoning_delta` 再发 `delta` |
| `capabilities.Capability` | `STREAMING / STRUCTURED_OUTPUT / TOOL_CALLING` | 功能能力枚举（与模态、思考正交） |

### 2.4 模型注册与路由（本次扩展核心）

| 类 | 主要方法 | 功能 |
|---|---|---|
| `ModelRegistry`（注册表 + **过滤链**） | `register(profile)` / `get(logical_model)` / `list()` | 模型档案注册与查询；支持运行期热注册（灰度） |
| | `match(needs: ModelNeeds) -> list[Candidate]` | **三维过滤链**（CoR）：功能能力 → 模态 → 上下文 → 思考 → 健康；**每个被淘汰的候选记录拒绝原因**（`capability_missing` / `modality_mismatch` / `context_overflow` / `thinking_unsupported` / `thinking_conflict` / `circuit_open`） |
| | `_filter_capability() / _filter_modality() / _filter_context() / _filter_thinking() / _filter_health()` | 各过滤节：单节只负责一个维度，返回 `(pass, reason)`；拒绝原因全部持久化，供 Eval 回放（PPT6 Q13） |
| `context.TokenEstimator`（**策略**） | `estimate(rendered_prompt, messages) -> TokenEstimate` | Token 估算：按 Provider 注入不同分词策略（真实 tokenizer / 字符启发式）；多模态 part 按类型估算（图像按分辨率档位） |
| `context.ContextPlanner` | `plan(candidate, estimate, needs) -> ContextPlan` | 上下文规划：`input_tokens <= max_input_tokens`；`output_budget = min(needs.max_output_tokens, max_output_tokens - 预留)`；返回 `fits / overflow_by / recommended_headroom` |
| `ModelRouter` | `async resolve(logical_model, needs) -> ResolvedModel` | 逻辑模型名 → 实际供应商模型；`requested_model` 与 `resolved_model` 双保留 |
| | `select_candidates()` | 调 `ModelRegistry.match`，得到带拒绝原因的候选集 |
| | `rank_candidates()` | 排序：能力匹配优先 → **上下文头寸（headroom 大的优先）** → **思考偏好（PREFERRED 时思考模型优先，FORBIDDEN 时排除）** → 优先级/成本/健康 |
| | `async fallback(decision) -> ResolvedModel` | 主模型失败 → 按序选备用；**fallback 同样要过模态/上下文/思考过滤** |
| | `record_rejection(candidate, reason)` | 候选与拒绝原因持久化（含 `modality_mismatch` / `context_overflow` 等） |
| | `no_compatible(needs) -> GatewayError` | 所有候选被淘汰 → `no_compatible_model`（附全部拒绝原因，便于诊断） |

**跨维度冲突示例**（路由要处理）：请求同时要 `thinking=REQUIRED` + `structured_output`，但推理模型往往不支持 JSON Schema 强约束 → 过滤链先按能力淘汰推理模型，再按思考淘汰非推理模型 → 无候选 → 返回 `no_compatible_model(thinking_conflict + capability_missing)`。拒绝原因列表就是给上层的最优诊断。

### 2.5 执行器与流式（含思考阶段）

| 类 | 主要方法 | 功能 |
|---|---|---|
| `Executor`（模板方法基类） | `async execute(plan)` | 统一管线：上下文规划 → 调用 → 校验 → 记账 |
| `NormalExecutor` | `execute(plan) -> GatewayResult` | 同步链路；思考模型返回 `reasoning` + `content` 分离；fallback/重试基准 |
| `StreamingExecutor` | `execute(plan) -> AsyncIterator[StreamEvent]` | 逐块转发；思考模型先发 `reasoning_delta`；**维护两个状态位**：`has_first_reasoning_delta`、`has_first_content_delta` |
| | `_enforce_thinking_budget()` | 思考预算管控：`reasoning tokens 上限` + `思考阶段 deadline`；超限截断思考、进入内容阶段或终止 |
| | `_on_upstream_error()` | 错误时决策：`has_first_content_delta=false` → 允许有限重试/fallback（思考阶段失败不产生已见内容）；`=true` → 只发 `failed` 终态（**不变量 2**） |
| `StructuredOutputService` | `attach_schema()` / `extract()` / `validate()` / `repair(max_attempts=2)` | 双层保证；思考模型的推理文本不参与 Schema 校验，只校验最终 `content` |
| `ProviderAdapter` | `chat()` / `stream()` / `translate_request()` / `translate_response()` | 翻译含**模态序列化**（图像 base64/URL、音频编码）；思考参数映射（`thinking budget` ↔ 供应商字段）；SDK 对象不离开 Adapter |
| `OpenAICompatibleClient` | `chat_completion()` / `stream_chat_completion()` | `max_retries=0`，重试权归 Gateway |

**TTFT 与思考模型**（PPT6 第八节"第一个有业务意义的 delta"的细化）：
- 思考模型的 `reasoning_delta` 对用户有业务意义（能看到"它在想"）→ **计入 TTFT**；
- 但换模型边界以 **首个 content delta** 为准——思考阶段失败且未发出内容时，用户未看到任何正文，允许 fallback。

### 2.6 错误分类表（在 PPT6 第九节基础上扩展）

| 阶段 | 典型错误 | 是否重试 |
|---|---|---|
| 认证 | API Key 无效、租户禁用 | 否 |
| 请求校验 | 参数非法、Schema 缺失、**模态声明非法** | 否 |
| Prompt | 缺变量、超过预算 | 修正请求后再试 |
| **上下文** | **输入超所有候选窗口（context_overflow）** | 否（须裁剪请求/换更大窗口配置） |
| 路由 | 无兼容模型（含**模态/思考不匹配**） | 配置变化后再试 |
| 排队 | 并发已满、截止时间不足 | 可拒绝或换池 |
| 连接 | 网络抖动、短暂 5xx | 有限重试 |
| 首 Token 前 | 429、超时、过载 | 有限重试或 Fallback |
| **思考阶段** | **思考超时/预算超限（首内容 delta 前）** | **有限重试或 Fallback**（无已见内容） |
| 已流式输出 | 连接中断（首内容 delta 后） | 不盲目重新生成 |
| 输出校验 | JSON/Schema 错误 | 有限修复 |
| 输出预算 | finish_reason=length（截断） | 视为失败：扩大预算或拆分任务，有限重试；**不解析残缺 JSON**（1.2 章） |
| 内容拒答 | 安全策略拒绝 | 不换模型绕过 |
| 副作用 | 工具已执行、响应已提交下游 | 禁止 fallback（避免重复副作用/内容不一致） |
| 预算/截止 | 成本预算耗尽、整体 deadline 已到 | 禁止（fallback 只会更慢更贵） |
| 合规/固定 | 数据驻留冲突、模型 pinned、Eval 回放 | 禁止（fallback 违反合规或破坏可复现性） |

### 2.7 Fallback 决策：什么情况下禁止 fallback

`FallbackPolicy.should_fallback(context: CallContext) -> FallbackDecision` 是**唯一的 fallback 闸门**，
输入 `CallContext`，输出 `(allow, reason)`。按禁令等级组织：

| 等级 | 场景 | 禁止原因 |
|---|---|---|
| **硬禁止**（任何情况不得 fallback） | 流已发出首个输出 delta（任意模态，含工具调用片段） | 不变量 2：内容/副作用已交付 |
| | 内容拒答（安全策略拒绝） | fallback=绕过安全策略（PPT6 错误表） |
| | 请求 `pinned` / `fallback_policy=NONE` | 调用方显式要求固定模型（合规/质量契约） |
| | 工具已执行或响应已提交下游（非流式同样适用） | 重新生成造成重复副作用或已交付内容不一致 |
| | 数据驻留/合规冲突 | fallback 目标可能把数据发往未授权区域/供应商 |
| | Eval 回放 / `reproducible=true` | 路由决策需可回放，fallback 破坏确定性 |
| **条件禁止**（仅同约束集内可 fallback） | `thinking=REQUIRED` | 只能 fallback 到同样支持思考的模型（`SAME_TIER`） |
| | 需要结构化输出/指定模态 | fallback 目标必须满足同等需求（三维过滤已保证） |
| | 成本预算不足 | 只能 fallback 到更便宜或同价模型；预算耗尽则直接拒绝 |
| **资源性禁止** | 整体 deadline 已到 / timeout budget 耗尽 | fallback 增加延迟，超过截止时间无意义 |
| | fallback 级联次数已达上限（如 ≤1 次） | 防止"换了一个又一个"的级联放大（有界原则） |
| **软约束**（允许但须记录） | 知识截止/领域差异、质量降级 | 允许 fallback 但必须记入 Trace（`fallback_reason=quality_tier`） |

**实现要点**：`RetryPolicy`（重试）与 `FallbackPolicy`（换模型）分离——重试是"同一模型再来一次"（约束少：仅错误分类 + 次数上限），
fallback 是"换一个模型"（约束多：上述全部禁令）。`GatewayService._execute_with_policy` 先问 `RetryPolicy`，再问 `FallbackPolicy`，
两次决策都写入 CallRecord（`retry/fallback/reason` 字段，PPT6 弹性维度）。

---

## 三、设计模式运用

| 设计模式 | 应用位置 | 解决 PPT 中的问题 |
|---|---|---|
| **Adapter 适配器** | `ProviderAdapter` + `OpenAICompatibleAdapter` | Base URL / 模型名 / Key / 结构化能力 / **模态序列化 / 思考参数**差异统一管理（PPT5 04/05） |
| **Factory 工厂** | `ProviderFactory`（`from_yaml()` 创建 Adapter） | Provider、模型档案、路由顺序、重试参数、价格移到 YAML（PPT6 小结 3） |
| **Chain of Responsibility 责任链** | `ModelRegistry.match` 三维过滤链（能力→模态→上下文→思考→健康），每节返回拒绝原因 | 拒绝原因持久化、Eval 可回放（PPT6 Q13）；单节职责单一 |
| **Strategy 策略** | `RoutingStrategy`、`RetryPolicy`（有界退避+jitter）、`FallbackPolicy`（禁令决策表）、`TokenEstimator`（按 Provider 分词策略）、`RepairStrategy` | 路由按多维需求匹配；fallback 按禁令表判定；估算策略可插拔；修复有限次数 |
| **Facade 门面** | `GatewayService` | 上层只依赖统一协议（不变量 3） |
| **Template Method 模板方法** | `Executor` → `NormalExecutor` / `StreamingExecutor` | 普通/流式共享编排链，思考阶段作为流式执行器的钩子 |
| **Repository 仓储** | `UsageRepository` | Token/Cost/TTFT/Latency/**reasoning tokens** 持久化 |
| **State 状态** | Run 取消状态机（running→cancelling→cancelled，CAS 更新） | 完成与取消竞态只留一个终态（1.3 章） |
| **Memento 备忘录** | Event Store 事件重放（Transport Resume）+ Checkpoint（loop_step/completed/next_cursor/context_digest/tool_state） | 断线恢复事件、崩溃恢复任务，不重跑模型（1.3 章） |
| **Registry 注册表** | `ModelRegistry`、`PromptBundleRegistry` | 模型档案按逻辑名注册；Prompt 按名称+版本渲染 |
| **Observer 观察者** | `StreamEvent` 事件序列 → SSE 编码器 | reasoning/delta/tool_call/usage/done 统一为 SSE 协议 |
| **Specification 规格** | `ModelNeeds` 作为过滤规格对象传入过滤链 | 需求声明与模型档案解耦，便于扩展新维度（如"隐私等级"） |
| **DTO / 协议校验** | `schemas.py` Pydantic 模型 | 请求入口/响应出口双重校验；`GatewayResult` 统一出协议 |
| **依赖注入** | `main.py` + FastAPI `Depends` | 生命周期组装；测试注入 `FakeAdapter` / `MockTransport` |

---

## 四、配置示例（gateway.example.yaml 模型档案）

```yaml
models:
  - logical_model: deepseek-chat
    provider: deepseek
    upstream_model: deepseek-chat
    input_modalities: [text]
    output_modalities: [text]
    context: { max_input_tokens: 64000, max_output_tokens: 8192, recommended_headroom: 4096 }
    thinking: { supported: false }
    capabilities: [streaming, structured_output, tool_calling]
    priority: 10
    price: { input: 0.001, output: 0.002 }

  - logical_model: deepseek-reasoner
    provider: deepseek
    upstream_model: deepseek-reasoner
    input_modalities: [text]
    output_modalities: [text]
    context: { max_input_tokens: 60000, max_output_tokens: 32768, recommended_headroom: 4096 }
    thinking:
      supported: true
      controllable: true
      default_enabled: true
      budget_range: [1024, 8192]      # 思考 token 预算区间
      reasoning_streaming: true        # 推理链可流式输出
    capabilities: [streaming]          # 推理模型常不支持强结构化约束 → 路由时按能力淘汰
    priority: 5
    price: { input: 0.0004, output: 0.0016, reasoning: 0.0008 }

  - logical_model: gpt-4o-vision
    provider: openai
    upstream_model: gpt-4o
    input_modalities: [text, image]    # 多模态：图像输入
    output_modalities: [text]
    context: { max_input_tokens: 128000, max_output_tokens: 16384, recommended_headroom: 8192 }
    thinking: { supported: false }
    capabilities: [streaming, structured_output, tool_calling]
    priority: 8
    price: { input: 0.005, output: 0.015 }

  - logical_model: tts-1
    provider: openai
    upstream_model: tts-1
    input_modalities: [text]
    output_modalities: [audio]         # 语音输出模态
    context: { max_input_tokens: 4096, max_output_tokens: 0 }
    thinking: { supported: false }
    capabilities: []
    priority: 10
    price: { input: 0.0, output: 0.015 }
```

---

## 五、场景时序图

> Mermaid 语法，GitHub / Typora / VS Code(Mermaid 插件) 可渲染。

### 5.1 场景一：正常文本请求（验收 1，含上下文校验）

```mermaid
sequenceDiagram
    autonumber
    participant A as Agent Loop
    participant API as routes.py /chat
    participant GW as GatewayService
    participant PS as PromptService
    participant TE as TokenEstimator
    participant MR as ModelRouter
    participant RG as ModelRegistry
    participant PA as ProviderAdapter
    participant UP as UpstreamClient
    participant US as UsageService

    A->>API: POST /chat {logical_model, prompt_ref:kb-qa@v2.1, messages, needs}
    API->>GW: chat(GatewayRequest)
    GW->>PS: render("kb-qa","v2.1",vars)
    PS-->>GW: RenderedPrompt(system, version, hash, context_budget)
    GW->>TE: estimate(rendered, messages)
    TE-->>GW: TokenEstimate(input=12k)
    GW->>MR: resolve(logical_model, needs, estimate)
    MR->>RG: match(needs)  # 能力→模态→上下文→思考→健康
    RG-->>MR: [candidate(deepseek-chat), 拒绝(others: reason...)]
    MR->>MR: rank(上下文头寸, 优先级, 成本, 健康)
    MR-->>GW: ResolvedModel(requested, provider=deepseek, actual=deepseek-chat)
    GW->>PA: chat(messages, model=actual, context_budget)
    PA->>UP: POST /v1/chat/completions
    UP-->>PA: ChatCompletion
    PA-->>GW: str + Usage(input/output tokens)
    GW->>US: record(模型·Prompt版本·Token·Cost·Latency·状态)
    API-->>A: GatewayResult(content, usage, cost)
```

### 5.2 场景二：未知模型（验收 2，unknown_model）

```mermaid
sequenceDiagram
    autonumber
    participant A as Agent Loop
    participant GW as GatewayService
    participant MR as ModelRouter
    participant RG as ModelRegistry
    participant US as UsageService

    A->>GW: chat({logical_model:"unknown-x"})
    GW->>MR: resolve("unknown-x", needs)
    MR->>RG: get("unknown-x")
    RG-->>MR: ✗ 未注册
    MR-->>GW: GatewayError(unknown_model, 404)
    GW->>US: record(错误码=unknown_model, 状态=failed)
    GW-->>A: GatewayError(unknown_model)
```

### 5.3 场景三：模板版本不存在（验收 3，unknown_prompt_template）

```mermaid
sequenceDiagram
    autonumber
    participant A as Agent Loop
    participant GW as GatewayService
    participant PS as PromptService
    participant US as UsageService

    A->>GW: chat({prompt_ref:kb-qa@v9.9})
    GW->>PS: get_bundle("kb-qa","v9.9")
    PS-->>GW: ✗ PromptTemplateNotFoundError
    GW->>US: record(错误码=unknown_prompt_template)
    GW-->>A: GatewayError(unknown_prompt_template, 404)
    Note over GW,A: 未触达上游，无模型调用发生
```

### 5.4 场景四：模板变量缺失（验收 4，missing_prompt_variable）

```mermaid
sequenceDiagram
    autonumber
    participant A as Agent Loop
    participant GW as GatewayService
    participant PS as PromptService
    participant US as UsageService

    A->>GW: chat({prompt_ref:kb-qa@v2.1, variables:{缺 question}})
    GW->>PS: render("kb-qa","v2.1",vars)
    PS->>PS: validate_variables(vars, bundle.input_schema)
    PS-->>GW: ✗ MissingPromptVariableError
    GW->>US: record(错误码=missing_prompt_variable)
    GW-->>A: GatewayError(missing_prompt_variable, 422)
    Note over GW,A: 渲染前 Schema 校验，失败不进上游请求
```

### 5.5 场景五：合法 JSON 但不符合 Schema（验收 5，schema_validation_failed）

```mermaid
sequenceDiagram
    autonumber
    participant GW as GatewayService
    participant PA as ProviderAdapter
    participant SO as StructuredOutputService
    participant US as UsageService

    GW->>PA: chat(messages, json_schema=bundle.output_schema)
    PA-->>GW: text（合法 JSON 但缺字段/类型错）
    GW->>SO: extract(text)
    SO-->>GW: dict
    GW->>SO: validate(dict, output_schema)
    SO-->>GW: ✗ ValidationFailed
    GW->>SO: repair(text, schema, max_attempts=2)  # 有界修复
    SO-->>GW: ✗ 仍失败
    GW->>US: record(错误码=schema_validation_failed, 校验结果=failed)
    GW-->>A: GatewayError(schema_validation_failed, 422)
    Note over GW,A: 不变量1: 未通过 Schema 校验的输出不能进入 Agent Loop
```

### 5.6 场景六：主模型失败 → 重试 → fallback 备用模型（验收 6）

```mermaid
sequenceDiagram
    autonumber
    participant GW as GatewayService
    participant EC as ErrorClassifier
    participant RP as RetryPolicy
    participant MR as ModelRouter
    participant PA1 as Adapter(主模型)
    participant PA2 as Adapter(备用模型)
    participant US as UsageService

    GW->>MR: resolve(...)
    MR-->>GW: 主模型
    GW->>PA1: chat(attempt=1)
    PA1-->>GW: ✗ 连接失败 / 短暂 5xx
    GW->>EC: classify(err, stage=CONNECTION)
    EC-->>GW: retryable=true
    GW->>RP: should_retry(attempt=1, max=2)?
    RP-->>GW: yes, backoff=0.5s(+jitter)
    GW->>PA1: chat(attempt=2)
    PA1-->>GW: ✗ 仍失败
    GW->>MR: fallback(主→备用, needs, estimate)  # 备用也过三维过滤
    MR-->>GW: resolved_model=备用
    GW->>PA2: chat(messages, model=备用)
    PA2-->>GW: str + Usage
    GW->>US: record(attempts=2, retry=1, fallback=主→备用, resolved_model)
    Note over GW,A: 不变量3: 主/备用模型走同一份请求/响应/错误协议
```

### 5.7 场景七：流式请求逐块产生 content.delta（验收 7）

```mermaid
sequenceDiagram
    autonumber
    participant A as Agent Loop
    participant API as routes.py /stream (SSE)
    participant GW as GatewayService
    participant SE as StreamingExecutor
    participant PA as ProviderAdapter
    participant UP as Upstream SSE
    participant US as UsageService

    A->>API: POST /stream {stream:true}
    API->>GW: stream(GatewayRequest)
    GW->>SE: execute(plan)
    SE->>PA: stream(messages, model)
    PA->>UP: POST /v1/chat/completions stream=true
    loop 逐块转发（边接收边转发）
        UP-->>PA: SSE chunk1..n
        PA-->>SE: delta(str) + usage 增量
        SE-->>API: StreamEvent(delta)
        API-->>A: data: {"content": {"delta": ...}}
    end
    UP-->>PA: [DONE]
    SE-->>API: StreamEvent(usage) → StreamEvent(done)
    SE->>US: record(TTFT=首个delta, total_latency, tokens)
    API-->>A: SSE: [DONE]
    Note over SE,US: 单一终态: 正常完成(done)
```

### 5.8 场景八：流开始后失败（验收 8，response.failed，禁止换模型重写）

```mermaid
sequenceDiagram
    autonumber
    participant A as Agent Loop
    participant API as /stream (SSE)
    participant SE as StreamingExecutor
    participant PA as ProviderAdapter
    participant US as UsageService

    SE->>PA: stream(messages, model=主)
    PA-->>SE: delta1
    SE-->>API: StreamEvent(delta1) → 已发给 Agent
    PA-->>SE: ✗ 连接中断
    SE->>SE: has_first_content_delta=true → 禁止 fallback / 换模型重生成
    SE-->>API: StreamEvent(failed, error=connection_error)
    API-->>A: data: {"response": {"failed": ...}}
    SE->>US: record(终态=error, partial usage, error_code)
    Note over SE,A: 不变量2: 流已输出首块内容后不能切换模型重新生成
```

### 5.9 场景九：Trace 查询（验收 9 / PPT6 第八节）

```mermaid
sequenceDiagram
    autonumber
    participant O as Operator / Agent
    participant API as GET /trace
    participant US as UsageService
    participant DB as SQLite

    O->>API: GET /trace?trace_id=run-42-step-7-call-3
    API->>US: query_trace(trace_id)
    US->>DB: SELECT ... WHERE call_id=?
    DB-->>US: CallRecord
    US-->>API: 模型·模态·Prompt版本·Token(含reasoning)·Cost·TTFT·Latency·attempts·拒绝原因·状态
    API-->>O: JSON
    Note over API,DB: run_id/step_id 关联 Agent Loop 层 Trace，call_id 关联 Gateway 层 Trace
```

### 5.10 场景十：能力路由 + 候选拒绝（PPT6 第五节）

```mermaid
sequenceDiagram
    autonumber
    participant GW as GatewayService
    participant MR as ModelRouter
    participant RG as ModelRegistry
    participant US as UsageService

    GW->>MR: resolve(logical_model, need={structured_output, streaming})
    MR->>RG: match(needs, 候选: A,B,C)
    RG-->>MR: A(全部能力), B(仅streaming), C(无)
    MR->>MR: rank(优先级, 成本, 健康状态)
    MR-->>GW: resolved=A
    MR->>US: record(候选=[A,B,C], 拒绝B: capability_missing, 拒绝C: capability_missing)
    Note over MR,US: 路由决策可被 Eval 回放和解释
```

### 5.11 场景十一：熔断 → 路由跳过 → fallback

```mermaid
sequenceDiagram
    autonumber
    participant GW as GatewayService
    participant MR as ModelRouter
    participant CB as CircuitBreaker
    participant PA1 as Adapter(主)
    participant PA2 as Adapter(备用)

    GW->>MR: resolve(...)
    MR->>CB: is_available(主)?
    CB-->>MR: OPEN（连续失败超阈值）
    MR-->>GW: 跳过主, resolved=备用, reason=circuit_open
    GW->>PA2: chat(messages, model=备用)
    PA2-->>GW: str + Usage
    Note over GW,PA2: 并发限制比 QPS 更重要；多副本需共享熔断/限流状态
```

### 5.12 场景十二（扩展）：多模态请求 → 按模态路由

```mermaid
sequenceDiagram
    autonumber
    participant A as Agent Loop
    participant GW as GatewayService
    participant MR as ModelRouter
    participant RG as ModelRegistry
    participant PA as Adapter(多模态)
    participant US as UsageService

    A->>GW: chat({messages:[text+image parts], needs:{}})
    GW->>GW: needs.infer_from_messages() → required_input={text,image}
    GW->>MR: resolve(logical_model, needs={input:[text,image]})
    MR->>RG: match(needs)
    RG-->>MR: 候选: gpt-4o-vision(✓), deepseek-chat(✗ 拒绝: modality_mismatch)
    MR-->>GW: resolved=gpt-4o-vision, 拒绝(deepseek-chat: modality_mismatch)
    GW->>PA: chat(messages含image_part, model=gpt-4o-vision)
    PA-->>GW: str + Usage
    GW->>US: record(模态=[text,image], 拒绝原因=modality_mismatch)
    Note over MR,US: 文本模型因模态不匹配被淘汰，拒绝原因持久化
```

### 5.13 场景十三（扩展）：上下文窗口检查 → context_overflow / 按上下文 fallback

```mermaid
sequenceDiagram
    autonumber
    participant A as Agent Loop
    participant GW as GatewayService
    participant TE as TokenEstimator
    participant MR as ModelRouter
    participant RG as ModelRegistry
    participant PA as Adapter(大窗口备用)
    participant US as UsageService

    A->>GW: chat({长文档 100k tokens, needs:{max_output:4096}})
    GW->>TE: estimate(rendered, messages)
    TE-->>GW: TokenEstimate(input=100k)
    GW->>MR: resolve(...)
    MR->>RG: match(needs)  # 上下文过滤节
    RG-->>MR: deepseek-chat: context_overflow(窗口64k < 100k)
    RG-->>MR: gpt-4o-vision: ✓ (窗口128k ≥ 100k, 头寸28k)
    MR-->>GW: resolved=gpt-4o-vision（上下文头寸更大的候选）
    GW->>PA: chat(...)
    PA-->>GW: str + Usage
    GW->>US: record(context_usage={input:100k/window:128k}, 拒绝原因=context_overflow)
    Note over GW,A: 全部候选溢出时 → no_compatible_model(context_overflow)，不触达上游
```

### 5.14 场景十四（扩展）：思考模型流式（reasoning_delta → content delta → usage）

```mermaid
sequenceDiagram
    autonumber
    participant A as Agent Loop
    participant API as /stream (SSE)
    participant GW as GatewayService
    participant SE as StreamingExecutor
    participant PA as Adapter(deepseek-reasoner)
    participant UP as Upstream SSE
    participant US as UsageService

    A->>API: POST /stream {thinking:{required:true, budget:4096}}
    API->>GW: stream(GatewayRequest)
    GW->>GW: 路由 → thinking 模型 (FORBIDDEN 请求会在此排除思考模型)
    GW->>SE: execute(plan)
    SE->>PA: stream(messages, thinking_budget=4096)
    PA->>UP: POST /v1/chat/completions (reasoning stream)
    loop 思考阶段（预算内）
        UP-->>PA: reasoning chunk1..n
        PA-->>SE: reasoning_delta
        SE-->>API: StreamEvent(reasoning_delta)  # 计入 TTFT
        API-->>A: data: {"reasoning": {"delta": ...}}
    end
    loop 内容阶段
        UP-->>PA: content chunk1..n
        PA-->>SE: delta
        SE-->>API: StreamEvent(delta)  # 首个 content delta 后禁止换模型
        API-->>A: data: {"content": {"delta": ...}}
    end
    UP-->>PA: [DONE]
    SE-->>API: StreamEvent(usage, reasoning=2840) → StreamEvent(done)
    SE->>US: record(reasoning_tokens=2840, thinking_budget=4096, cost(含reasoning单价))
    API-->>A: SSE: [DONE]
    Note over SE,US: 思考阶段失败且无内容发出 → 允许 fallback；有内容后 → 只发 failed
```

### 5.15 场景十五（扩展）：思考阶段超时 → 首内容前 fallback

```mermaid
sequenceDiagram
    autonumber
    participant SE as StreamingExecutor
    participant PA1 as Adapter(推理模型A)
    participant PA2 as Adapter(推理模型B/非思考模型)
    participant MR as ModelRouter
    participant US as UsageService

    SE->>PA1: stream(thinking_budget=4096)
    PA1-->>SE: reasoning_delta1..n（无内容）
    PA1-->>SE: ✗ 思考超时 / 上游错误
    SE->>SE: has_first_content_delta=false → 允许重试/fallback
    SE->>MR: fallback(needs, estimate)
    MR-->>SE: resolved=模型B
    SE->>PA2: stream(...)
    PA2-->>SE: delta1 (content)
    SE->>US: record(attempts=2, fallback=思考阶段失败, 无已见内容)
    Note over SE,A: 思考阶段的失败不违反不变量2——用户未看到任何正文
```

### 5.16 场景十六（扩展）：内容拒答 / pinned / deadline → 禁止 fallback

```mermaid
sequenceDiagram
    autonumber
    participant A as Agent Loop
    participant GW as GatewayService
    participant EC as ErrorClassifier
    participant FP as FallbackPolicy
    participant PA as Adapter(主)
    participant US as UsageService

    A->>GW: chat({pinned:true, needs})
    GW->>PA: chat(attempt=1)
    PA-->>GW: ✗ 安全策略拒绝(refusal) / 鉴权失败
    GW->>EC: classify(err, stage=CONTENT_REFUSAL)
    EC-->>GW: retryable=false
    GW->>FP: should_fallback(CallContext{refusal=true, pinned=true})
    FP-->>GW: ✗ 禁止（reason=refusal_bypass / pinned_model）
    GW->>US: record(终态=refusal, fallback=禁止, reason)
    GW-->>A: GatewayError(refusal, 403)
    Note over GW,A: fallback=绕过安全策略/违反固定模型契约，任何情况下不允许
```

### 5.17 场景十七（1.3 章补充）：Run 生命周期分离 + 统一事件协议

```mermaid
sequenceDiagram
    autonumber
    participant C as Client (Web/CLI/IDE)
    participant API as routes.py
    participant RS as RunStore
    participant LOOP as Agent Loop（平台层）
    participant AD as ModelAdapter
    participant ES as EventStore
    participant SG as SSE Gateway

    C->>API: POST /runs {task, needs}
    API->>RS: create_run() → run_id
    API-->>C: 202 {run_id}
    C->>API: GET /runs/{id}/events (EventSource, Last-Event-ID)
    API->>SG: subscribe(run_id)
    LOOP->>AD: stream(messages)   # Loop 不碰 HTTP
    AD-->>LOOP: ModelStreamEvent(delta/usage/finish)
    LOOP->>ES: append(run.started / text.delta / ...)
    ES-->>SG: 通知（Redis，可丢）
    SG-->>C: SSE: event:text.delta data:{run_id, seq:17, ...}
    C->>API: POST /runs/{id}/cancel
    API->>RS: cancel(run_id)  # CAS: running→cancelling
    RS->>LOOP: 传播取消信号（协作式：await 前检查）
    LOOP-->>ES: run.cancelled（唯一终态）
    SG-->>C: SSE: event:run.cancelled
    Note over LOOP,SG: Loop 生产事件 / Gateway 传输事件 / Client 只渲染不解析供应商协议
```

### 5.18 场景十八（1.3 章补充）：断线重连 → 事件重放（不重跑模型）

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant SG as SSE Gateway
    participant ES as EventStore
    participant LOOP as Agent Loop

    C->>SG: GET /runs/{id}/events (Last-Event-ID: 42)
    Note over C,SG: 网络抖动 → 订阅断开（Run 继续执行）
    C->>SG: 重连 GET /runs/{id}/events (Last-Event-ID: 42)
    SG->>ES: SELECT * WHERE run_id=? AND seq > 42 ORDER BY seq
    ES-->>SG: seq 43..N 事件
    SG-->>C: 重放 seq 43..N
    Note over SG,ES: Transport Resume：恢复的是 Harness Event 不是模型 Token；客户端按 seq 去重，不重复计费
```

### 5.19 场景十九（1.2 章补充）：输出被预算截断（finish_reason=length）

```mermaid
sequenceDiagram
    autonumber
    participant GW as GatewayService
    participant PA as ProviderAdapter
    participant EC as ErrorClassifier
    participant US as UsageService

    GW->>PA: chat(messages, max_tokens=400)
    PA-->>GW: finish_reason="length"（输出被预算截断）
    GW->>GW: 半截 JSON/内容不能当作完整结果使用
    GW->>EC: classify(OutputTruncated, stage=OUTPUT_BUDGET)
    EC-->>GW: 可重试（扩大预算 / 拆分任务）
    GW->>US: record(finish_reason=length, truncated=true)
    Note over GW: 有限次数内扩大预算重试或拆分任务；仍失败返回明确错误，不"尽量解析"残缺输出
```

### 5.20 场景二十（1.5 章补充）：Repair Loop 校验纠错 + 降级链路

```mermaid
sequenceDiagram
    autonumber
    participant A as Agent Loop
    participant GW as GatewayService
    participant SO as StructuredOutputService
    participant PA as ProviderAdapter
    participant CACHE as 合法缓存
    participant US as UsageService

    GW->>SO: validate(text, schema)
    SO-->>GW: ✗ ValidationError（字段/位置/原因，可诊断）
    GW->>PA: chat(messages + 校验错误反馈, attempt=1)  # 哪里错/为何错/允许改什么
    PA-->>GW: 新输出
    GW->>SO: validate(...)
    SO-->>GW: ✗ 再次失败
    GW->>PA: chat(... + 反馈, attempt=2)
    PA-->>GW: 新输出
    GW->>SO: validate(...)
    SO-->>GW: ✗ 仍失败（达到修复上限）
    GW->>CACHE: 查询（任务键 + 协议版本 + 有效期）
    CACHE-->>GW: ✓ 合法缓存 → DEGRADED / ✗ 无缓存
    GW-->>A: FAILED decision=None（不猜测继续执行）
    Note over GW,US: 处理顺序：修复 → 缓存 → 失败；Repair Loop 只重新生成决策，不执行任何工具
```

---

## 六、三条不变量与 PPT 验收的对应

| PPT 要求 | 实现落点 |
|---|---|
| 不变量 1：未通过 Schema 校验的输出不能进 Agent Loop | `StructuredOutputService.validate/repair` + `GatewayService` 返回前检查 `validation_status`；思考模型的 `reasoning` 不参与业务校验 |
| 不变量 2：流已输出首块后不能切换模型重新生成 | `StreamingExecutor.has_first_content_delta`（思考阶段失败因无已见内容，允许 fallback）；首内容 delta 后只发 `failed` 终态 |
| 不变量 3：主/备模型同协议 | 统一领域模型 `GatewayRequest/GatewayResult/GatewayError`；fallback 只换 Adapter，且**备用模型同样过模态/上下文/思考过滤** |
| 业务 Agent 代码不出现供应商 Key / Base URL | 密钥只存 `config.py`（环境变量），`ProviderFactory` 注入 Adapter；API 层只暴露逻辑模型名 |
| 关闭 SDK 隐式重试，避免三层重试相乘 | `OpenAICompatibleClient(max_retries=0)`，重试次数唯一由 `GatewayService._execute_with_policy` + `RetryPolicy` 控制 |
| 重试不真的等待（测试） | `tests/` 用 `MockTransport` 模拟超时/错误，验证重试次数与退避策略 |
| OpenAI Compatible 只做外部接口 | `routes._normalize_request` 在 API Layer 完成协议转换，内部一律走领域模型 |
| 路由按需求而非名称（本版扩展） | `ModelRegistry.match` 三维过滤链（能力/模态/上下文/思考）+ `rank_candidates` 按头寸/成本/健康排序 |

---

## 七、关键设计决策备忘（含扩展面试题）

1. **Q1** 为什么 OpenAI Compatible 不能作为内部领域模型？→ 业务逻辑若跟随 OpenAI 协议，任一供应商变化都会穿透到 Agent；领域模型 + Adapter 双翻译才能隔离。**模态/思考参数在各供应商的字段完全不同，更需要领域层归一化**。
2. **Q3（扩展）** 逻辑模型名 vs 供应商模型名？→ 上层只声明需求（模态/上下文/思考/能力），实际端点由 Router + 注册表决定；`requested_model` 与 `resolved_model` 双保留。
3. **为什么模态必须进路由？**→ 图像/音频/视频请求落到文本模型会直接失败或静默降级；在网关层按 `input_modalities` 过滤并持久化 `modality_mismatch`，比上游报错可诊断得多。
4. **为什么上下文检查要在网关做？**→ 请求 100k tokens 时，64k 窗口的模型要么被上游截断（丢信息），要么直接报错；网关用 TokenEstimator 预检，按头寸排序选模型，全溢出时给 `context_overflow` 而不是模棱两可的上游错误。
5. **为什么 reasoning tokens 要单独记账？**→ 推理 token 常按不同单价计费（如 deepseek-reasoner 的 thinking 定价），且思考预算直接决定成本与延迟；`Usage.reasoning` 独立成字段，成本按 `price.reasoning` 分项估算。
6. **思考模型的 fallback 边界为什么是"首内容 delta"而不是"首 delta"？**→ 用户看到 reasoning 进度但未看到正文时，换模型不会产生"内容拼接"；用 `has_first_content_delta` 判定，既守住不变量 2，又不浪费一次可挽救的调用。
7. **Q11** 为什么只限 QPS 不够？→ 一个慢请求（尤其思考模型，TTFT 可达数十秒）会长期占用并发槽位；用并发信号量 + timeout/deadline 预算双重保护。
8. **Q16** Idempotency-Key 解决什么？→ 幂等去重下游重放；但供应商已计费的请求无法回滚，故不能保证避免重复计费。
9. **Q17** Metrics / Logs / Traces / Cost Ledger 分工？→ Metrics 聚合趋势，Logs 单次细节，Trace 串联链路，Cost Ledger 成本归因（含 reasoning 分项）。
10. **Q18** Gateway 为什么不能据 final 文本标记任务完成？→ 任务终态属于 Agent Harness；Gateway 只返回模型执行结果（含模态/上下文/思考维度的完整记录）。

### 扩展：Fallback 禁令相关面试题

11. **为什么 fallback 不能"失败就换"，而要一张禁令决策表？**→ 换模型是行为变更而非透明重试：安全（拒答绕过）、副作用（工具已执行/响应已提交）、合规（数据驻留/固定模型）、确定性（Eval 回放）、资源（deadline/预算）都可能被 fallback 破坏。默认保守，`FallbackPolicy` 是唯一闸门。
12. **为什么 Retry 与 Fallback 要分离设计？**→ 重试语义是"同一模型、同一协议再来一次"，只受错误分类与次数上限约束；fallback 语义是"换模型"，必须重新过模态/上下文/思考过滤 + 上述全部禁令。混在一起会导致重试次数与 fallback 次数相互污染（PPT5 的调用爆炸问题在换模型维度同样存在）。
13. **哪些"失败"其实 fallback 也救不了？**→ 认证/请求校验错误（请求本身不合法）、context_overflow（所有候选窗口都不够）、pinned 模型本身故障（契约不允许替换）、成本预算耗尽（换更贵模型更糟）、提示词注入/输入审核未过（换模型是绕过审核而非修复）。这类错误应直接返回稳定错误码，让上层修请求，而不是网关静默换模型。

---

## 八、术语澄清：重试 / fallback / 回放 / 续传

| 术语 | 含义 | 触发者 | 对象 | 关键约束 |
|---|---|---|---|---|
| **重试** Retry | 同一模型、同一 prompt 重新发起一次请求 | Gateway（按错误分类） | 同一模型 | 有界次数、指数退避+jitter、关闭 SDK 隐式重试（PPT5 09） |
| **Fallback** | 主模型失败（重试耗尽或判定可换）→ 换备用模型 | Gateway（FallbackPolicy） | 备用模型 | 三维过滤 + 禁令清单（2.7 节） |
| **修正后再试** | 请求本身问题（缺变量/超预算/无兼容模型），客户端修好重发 | 客户端/上层 | 新请求 | 网关不自动重试此类错误，返回稳定错误码（PPT6 错误表） |
| **回放 Replay（Eval）** | 复现"当时为什么选这个模型"的决策过程 | 运营 / Eval | 路由决策记录 | 候选 + 拒绝原因 + Prompt 版本持久化，决策可解释（PPT6 五/八节、Q13） |
| **请求重放（幂等）** | 同一请求被重复提交（如客户端刷新重发同一 prompt） | 客户端 | 同一请求 | Idempotency-Key 去重；**不能避免供应商重复计费**（PPT6 Q16、幂等性边界） |
| **续传 Resume** | 事件级断线续传：Event Store 按 seq 重放（Transport Resume）；**Token/内容级拼接不支持** | 客户端 Last-Event-ID / 服务端 Event Store | Harness 事件 | 恢复的是事件不是 Token，不重跑模型、不重复计费（1.3 章 8.4） |

---

## 九、1.2–1.5 章节补充的 Gateway 实现细节

> 本节把 1.2（模型 API 与 Harness）、1.3（Streaming）、1.4（Prompt 工程）、1.5（Structured Output）
> 四章中可直接落入 Gateway 的规范收编进来。标注出处以便回查。

### 9.1 双 API 形态与 Adapter 协议（1.2 章 06/22）

| 形态 | 定位 | Gateway 决策 |
|---|---|---|
| Chat Completions | 兼容基线：多供应商统一接入的共同稳定形态 | `/v1/chat/completions`（必选外部接口） |
| Responses API | 面向输出项：多模态输入 + function_call/reasoning/refusal 显式输出项 | `/v1/responses`（可选，服务 Agent 类应用） |

- 内部统一为领域模型；`ResponsesAdapter` 把多事件流做 **id-merge 归一化**（1.3 章 18 页）
- **Adapter 契约应携带**：返回类型（文本/结构化结果/工具请求）、usage、finish_reason；**不暴露** SDK 内部类型、嵌套 provider 字段、不一致命名（1.2 章 22 页）
- `ModelStreamEvent(type, data)` 用 frozen dataclass 表达（1.3 章 18 页）；三个 Adapter（DeepSeek / Responses / vLLM-TGI）同一内部协议

### 9.2 采样参数契约（1.2 章 10–13）

| 参数 | 控制对象 | 默认策略 |
|---|---|---|
| `temperature` | 采样随机性（不是"聪明程度"） | 默认 0.2：稳定、可回归；程序消费的输出一律低随机性 |
| `top_p` | 候选 token 概率质量范围 | 与 temperature **二选一**，不同时大幅调节（无法解释/回归） |
| `max_tokens` | 输出预算 + **停止条件** | `finish_reason=length` 视为失败（OutputTruncated），不解析残缺 JSON |

- **能力校验**：thinking 模式不允许修改 temperature → `ModelRegistry` 需声明 generation 参数支持面（参数白名单，1.2 章 11 页）
- **参数版本化**：`gen-config-v3.json` + `regression-set-2026-08.json` 绑定；一次实验只改一个变量（1.2 章 12 页）；GenerationParams 纳入 PromptBundle（PPT6 已有"默认逻辑模型和生成参数"）

### 9.3 上下文预算完整算法（1.2 章 14–15）

```
system + 用户输入 + 历史消息 + 工具结果 + 预留输出 ≤ context window
裁剪算法（倒序）：扫描历史 → 累计不超过预算 → 保留最近的 → system/user 常驻
生产要求：目标模型 tokenizer 计数 + 为输出预留 token + 摘要/RAG 降级
```
- 落地：`ContextPlanner.trim(history, budget)`（裁剪）+ `ContextPlanner.reserve_output()`（输出预留）
- 三个陷阱：输入越长可用输出越少；工具结果挤掉任务信息；超窗粗暴截断 = 喂"残缺的世界"
- **消息 roles 是运行时状态数组**：system=全局契约 / user=唯一面向模型的用户输入位置 / assistant=已作决定（多轮连续性）/ tool=外部观察结果（可追溯）；不拼成大字符串（1.2 章 08，裁剪/审计/重放的前提）

### 9.4 统一事件协议 Harness Event（1.3 章 14–18）

```python
RunEvent: schema_version="1" | run_id | seq(≥0) | type | created_at | data: dict
EventType: run.started / text.delta / tool.started / tool.completed / run.retrying
           / run.completed / run.failed / run.cancelled   # 8 业务 + 2 终态
```
- **三层协议**：HTTP chunked（字节）→ SSE 帧（event/data/id/retry/heartbeat）→ Harness 事件（业务语义）；`1 Token ≠ 1 SSE ≠ 1 Chunk`，Client 用"无限字节流 + 状态机"解析（1.3 章 09）
- `encode_sse` / `encode_heartbeat` 为纯函数；**心跳不占业务 seq**；SSE 编码 6 项测试矩阵（Unicode 往返/换行转义/引号反斜杠/空 delta 不漂移 seq/>64KB/拆包粘包恢复）（1.3 章 15）
- **不透明转发供应商 chunk**（1.3 章 12）：4 类后果（前端依赖具体 SDK/换模型全员改/工具取消重试无统一事件/泄露内部字段）；边界 = `DeepSeekChunk → ModelStreamEvent → RunEvent → SSE bytes`，Adapter 是协议边界，Harness Event 是业务边界
- **模型事件 ≠ Run 事件**：`model.finished ≠ run.completed`；文本结束 ≠ 任务成功（正常/截断/失败/取消四态区分）（1.3 章 20）

### 9.5 Run 生命周期：创建/订阅/控制分离（1.3 章 11/21/28–31）

```
POST /runs            → 202 + run_id（创建后台任务）
GET  /runs/{id}/events → SSE 订阅（Last-Event-ID 断线重连，不重新发起模型请求）
POST /runs/{id}/cancel → 显式控制（断开连接 ≠ 取消任务）
```
- **Run Store**：任务状态不依赖单次请求生命周期；内存起步 → 生产 `PostgreSQL(事实, (run_id,seq) 唯一约束)` + `Redis(通知, 可丢)`；**通知可以丢，事实事件不能丢**（1.3 章 37）
- **取消体系**：协作式取消（每个 await 前检查取消 token）为主，强制 Task.cancel 兜底；**状态机 running→cancelling→cancelled**（CAS：`WHERE status IN ('created','running')`）；`CancelledError` 是控制信号，不得用 `except Exception` 吞掉（1.3 章 29–31）
- **取消保存 6 字段**：已输出文本 / last_seq / Loop 步骤 / 工具状态(call_id,是否已发出) / Token 用量 / 取消原因；**检查点 ≠ 续跑点**（半截 JSON/SQL/Patch 不可提交，但可被客户端重放）（1.3 章 32）
- **工具取消分级**：可重试（只读）/ 中等代价（shell：SIGTERM）/ 不可逆（邮件/支付：查询外部状态，禁止盲目重放）；**超时 ≠ 未发生，unknown 是必须建模的状态**（1.3 章 30）

### 9.6 恢复体系：Transport Resume / Model Retry / Task Resume（1.3 章 33–39）

| 恢复类型 | 含义 | 触发条件 | 机制 |
|---|---|---|---|
| Transport Resume | 恢复事件传输 | 客户端断线 | Event Store 按 seq 重放（Last-Event-ID），**不重新调用模型** |
| Model Retry | 重新调用模型 | **尚未产生业务事件** | 由 `emitted_business_event` 标志控制；已发出事件 → 走重放不重跑 |
| Task Resume | 从检查点继续 | Worker 崩溃 | Checkpoint 6 字段：loop_step/completed/next_cursor/context_digest/tool_state/version |

- **失败 5 阶段决策链**（1.3 章 33）：连接/响应（无事实 → 有限重试）→ 首事件（role chunk）→ 持续事件（大量 delta → 重放不重跑）→ 终态（唯一）
- **重试白名单/黑名单**（1.3 章 35）：允许 {DNS, 网络失败, 429, 503}；禁止机械重试 {认证失败, 参数错误, Schema 错误, 内容拒答}；6 项限制：max_attempts / max_total_seconds / whitelist / exp backoff / jitter / Run budget
- **恢复矩阵 4 条件**（1.3 章 39）：客户端断线+短暂 → 重新订阅（服务端无动作）；客户端断线+长期 → 后台清理 Run；Worker 崩溃+未落地 → 读 Checkpoint 重跑未完成步骤；Worker 崩溃+外部副作用 → unknown 状态 + 人工确认

### 9.7 Structured Output：三层校验 + 全有或全无 + Repair Loop（1.5 章 04–09）

- **三层校验**：JSON 语法 → 字段结构（缺失/类型/未知动作）→ 业务组合（如 finish 必须有 answer）；**全有或全无**：action 缺失不能默认 finish，未知字段不能删后继续（1.5 章 07）
- Pydantic 四职责闭环：定义类型 / `model_json_schema()` 生成 Schema / `model_validate_json()` 校验+对象 / 可诊断错误（每条错误有位置、类型、原因）（1.5 章 05）
- **Repair Loop 反喂协议**：只反喂"哪里错了 / 为什么错 / 允许修改什么"三类信息；最多 2–3 次；**只重新生成决策，不执行任何工具**（三次失败≠三次业务副作用）（1.5 章 08）
- **不反喂给模型的错误**：网络超时/限流 → 调用层退避重试；权限不足 → 立即拒绝/请求授权；知识库不可用 → 停止/切换/转人工（1.5 章 08）
- **失败三态**：OK（合法决策进 Loop）/ DEGRADED（合法缓存：同问题近期只读答案，校验任务键+协议版本+有效期）/ FAILED（decision=None）；**处理顺序：修复 → 缓存 → 失败**（1.5 章 09）

### 9.8 Prompt 版本治理与注入防线（1.4 章 14–16 / 13–14）

- **语义化版本**：1.0.1 补丁（文案）/ 1.1.0 次版本（规则示例，行为可预期变化）/ 2.0.0 主版本（角色/目标/输出协议改变）；不用 `final_v3` 命名；每次变化配变更记录 + 最小回归（1.4 章 15–16）
- **最小回归集**：正常样例 + 边界样例 + 注入样例；调用日志记录 Prompt 名称/版本/模型/执行结果（1.4 章 16）→ 对应 Gateway 每次调用的 `prompt_version + hash`
- **Prompt 注入三道防线落地**（1.4 章 13–14）：① 分离指令与数据——稳定规则在 System，外部内容进数据区域（渲染时定界符隔离）；② 声明信任边界；③ 高风险动作（外发/写入/命令执行）由程序/Harness 拦截，**不靠模型自觉**
- **模板设计五要素**（1.4 章 12）：名称+当前版本 / 必填变量及含义 / 变量长度与内容边界 / 固定规则与数据区域 / 缺失变量的失败方式

### 9.9 错误事件协议与 Trace（1.3 章 40/43）

```json
run.failed: { "type": "run.failed", "data": { "code": "TOOL_TIMEOUT",
  "stage": "tool.completed", "retryable": false, "hint": "需确认是否 unknown 状态" } }
```
- 客户端可见 4 项：稳定错误码 / 是否可重试 / 恢复方式 / 失败阶段定位；服务端保留 5 项：原始异常 / Trace ID / Request ID / Token 使用 / 工具副作用状态（1.3 章 40）
- **不暴露**：API Key / Prompt 原文 / 内部堆栈
- **Trace 14 字段**（1.3 章 43）：trace_id / run_id / 模型版本 / Prompt 版本 / 首 Token 时间 / 总耗时 / Token 使用 / 重试次数 / **重连次数** / **取消延迟** / **工具调用** / **checkpoint** / 最终状态 / 错误码；Trace 是设计的第一性，不是出问题才查

### 9.10 测试补充（1.3 章 15/44）

- SSE 编码 6 项矩阵（见 9.4）；Harness 11 项边界：SSE 编码 / 拆包恢复 / 粘包处理 / seq 顺序 / 事件去重 / 断线续传 / 取消传播 / 完成-取消竞态 / 流失败恢复 / checkpoint 恢复
- "Harness 的 bug 都是小颗粒度边界条件，不是大架构错误"——把 `encode_sse`、SSE 解析器、取消状态机当纯函数/状态机单独单测

### 9.11 课程衔接（1.5 章 11 页）

1.5 章结尾明确 Gateway 的由来：**把 Prompt、Schema、Pydantic 校验、错误处理和模型调用封装成统一入口**——即本设计文档的核心目标；Agent Loop / Tool Runtime / Harness 状态机不在 Gateway 职责内（Gateway 只返回模型执行结果）。
