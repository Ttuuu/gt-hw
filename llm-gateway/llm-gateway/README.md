# LLM Gateway — 统一模型调用服务

> 依据课程 PPT（`agent-ppt/5-LLM Gateway 大模型网关.pdf` 1.6 + `6-阶段一：LLM 统一模型调用服务.pdf` 1.7，
> 并吸收 1.2–1.5 章实现细节）实现的 Python 版模型网关。
> 架构设计说明见同目录 `../llm-gateway-architecture.md`（9 节 20 张时序图）。

## 特性

- **协议隔离**：OpenAI Compatible 只做外部接口，内部走领域模型（`requested_model`/`resolved_model` 双保留）
- **上游格式兼容（强制要求）**：`kind: openai | anthropic | fake`——OpenAI Compatible 与 Anthropic Messages 两种上游格式都归一化到统一领域协议；**客户端只暴露平台协议 `/chat`**，上游格式对客户端无感知
- **一逻辑模型多路由（类 new-api 多渠道）**：`routes[]` 多通道 + `strategy: priority | weighted_round_robin` + `weight`；通道级 fallback（同模型换通道）→ 模型级 fallback
- **模态降级（degraded）**：视觉模型不可达时，自动剥离图片/音视频降级到文本模型（按优先级/成本选最便宜者），响应标记 `degraded:true`，Trace 记录 `degraded=1`
- **流式 checkpoint（1.3 断线续传）**：流式内容周期性落库，`GET /streams/{request_id}/checkpoint` 可恢复；`LLM_GATEWAY_STREAM_CHECKPOINT_ENABLED` 默认关闭
- **cached 定价 + OpenAI 错误形状**：`price.cached` 独立单价；错误体按 OpenAI 格式（`type/code/param`），429 带 `Retry-After`；请求响应带 `X-Request-ID`（并透传上游）
- **主动健康探测（new-api 风格）**：`HealthChecker` 定时向上游发短请求（max_tokens=1），失败则 `provider_unhealthy` 不可路由；`POST /health/check/{model}` 可按需测试单模型
- **三维路由**：按 能力 / 模态 / 上下文 / 思考 过滤，按 思考偏好 → 优先级 → 头寸 → 成本 排序；拒绝原因持久化可回放
- **重试与 Fallback 分离**：有界指数退避 + jitter；`FallbackPolicy` 禁令决策表（拒答/pinned/首块后/副作用/预算/合规）
- **流式**：`reasoning_delta`→`delta`→`usage`→`done` 单一终态；首内容后不换模型（不变量 2）
- **结构化输出**：三层校验（语法→结构→业务组合）+ 全有或全无 + Repair Loop（有界反喂修复）
- **Prompt Bundle**：名称 + 语义化版本 + 受限渲染 + 变量 Schema 校验 + 版本 hash
- **Run 生命周期**：创建/订阅/控制分离（`POST /runs` + SSE + cancel 状态机）+ Last-Event-ID 事件重放
- **可观测**：Token（含 reasoning 分项）/ Cost / TTFT / Latency 落 SQLite，Trace 查询
- **前端控制台**：`/ui` 单页应用——聊天（多 key/图片/模板/流式）、五主题场景演示、用量计费、网关日志（详见下文「前端控制台」）
- **测试**：162 个用例全绿（SSE 编码 6 项矩阵、路由/重试/fallback 边界、模态降级、API 与管理接口集成）

## 目录结构

```
llm-gateway/
├── app/
│   ├── api/          # routes.py(FastAPI) / schemas.py / deps.py(容器组装)
│   ├── core/         # errors(错误分类) / auth / ratelimit / circuit_breaker
│   ├── domain/       # modality / capabilities / model_profile / model_request / messages / result / events / run_event
│   ├── services/     # gateway(编排) / registry(过滤链) / router / fallback / context / prompts / structured
│   │                 # executor / adapters(FakeAdapter) / upstream / usage(SQLite) / runs / sse
│   ├── config.py     # pydantic-settings + YAML 加载
│   └── main.py       # create_app 应用工厂
├── tests/            # 19 个测试文件，162 用例
├── gateway.example.yaml
├── pyproject.toml
├── Dockerfile
└── docker-compose.yml
```

## 快速开始

### 1. 安装

```bash
cd llm-gateway
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

### 2. 配置

编辑 `gateway.example.yaml`：

- `providers`: 供应商连接信息（`kind` 声明格式，`api_key_env` 指定环境变量名）
- `models`: 模型注册档案（模态 / 上下文 / 思考 / 能力 / 定价 / 优先级）
- `prompts`: Prompt Bundle 注册

**密钥管理（推荐）**：不要在 yaml 里写真实密钥，用 `.env` + 环境变量：

```bash
cp .env.example .env     # 填入真实密钥（.env 已被 gitignore，不会入库）
# 或直接 export
export DEEPSEEK_API_KEY=sk-xxx
export ZHIPU_API_KEY=xxx.yyy
export ANTHROPIC_API_KEY=sk-ant-xxx
```

内置 `fake` provider：**无需任何真实密钥**，离线可跑通全部链路（演示/测试用）。

> 常见错误：把密钥直接填在 `api_key_env` 字段里是无效的——该字段是**环境变量名**，代码读取 `os.environ[name]`。

### 3. 启动

```bash
# 方式一：uvicorn
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# 方式二：python -m
python -m app.main

# 方式三：Docker
docker compose up --build
```

验证：

```bash
curl http://127.0.0.1:8000/health
# {"status":"ok","models":10,"metrics":{...}}

# 启动后打开浏览器使用前端控制台：
#   http://127.0.0.1:8000/ui/
```

### 4. 配置项（环境变量，前缀 `LLM_GATEWAY_`）

| 变量 | 默认 | 说明 |
|---|---|---|
| `LLM_GATEWAY_API_KEYS` | `["dev-key","app-a","app-b"]` | 允许的 API Key 列表（多应用模拟） |
| `LLM_GATEWAY_AUTH_ENABLED` | `true` | 是否启用鉴权 |
| `LLM_GATEWAY_MODELS_YAML` | `gateway.example.yaml` | 模型/Provider/Prompt 配置 |
| `LLM_GATEWAY_SQLITE_PATH` | `:memory:` | 用量存储路径 |
| `LLM_GATEWAY_RETRY_MAX_ATTEMPTS` | `3` | 重试上限（总调用次数） |
| `LLM_GATEWAY_RETRY_BASE` / `_MAX_DELAY` / `_JITTER` | `0.5` / `8.0` / `0.2` | 指数退避参数 |
| `LLM_GATEWAY_REPAIR_MAX_ATTEMPTS` | `2` | 结构化输出修复上限 |
| `LLM_GATEWAY_FALLBACK_MAX` | `1` | fallback 级联上限 |
| `LLM_GATEWAY_DEADLINE_DEFAULT_MS` | `120000` | 请求超时预算 |
| `LLM_GATEWAY_COST_BUDGET` | `null` | 单请求成本预算 |
| `LLM_GATEWAY_HEALTH_PROBE_ENABLED` | `true` | 主动健康探测开关 |
| `LLM_GATEWAY_HEALTH_PROBE_INTERVAL` | `30` | 探测周期（秒） |
| `LLM_GATEWAY_HEALTH_PROBE_TIMEOUT` | `5` | 单次探测超时（秒） |
| `LLM_GATEWAY_STREAM_CHECKPOINT_ENABLED` | `false` | 流式 checkpoint 开关（默认关，避免未评估就存正文） |
| `LLM_GATEWAY_STREAM_CHECKPOINT_FLUSH_INTERVAL` | `1` | checkpoint 落库周期（秒） |
| `LLM_GATEWAY_STREAM_CHECKPOINT_MAX_CHARS` | `200000` | checkpoint 保留的最大字符数 |

### 供应商格式（`providers.kind`）

| kind | 适配器 | 说明 |
|---|---|---|
| `fake`（默认缺省） | FakeAdapter | 离线演示/测试，无需密钥 |
| `openai` | OpenAICompatibleAdapter | OpenAI Compatible 上游（默认） |
| `anthropic` | AnthropicAdapter | Anthropic Messages 上游（`max_tokens` 必填、thinking budget、多模态 image block 自动翻译） |
| `responses` | OpenAIResponsesAdapter | OpenAI **Responses API** 上游（作业选型：DeepSeek v4 pro → Responses；instructions/input items/text.format/reasoning 翻译） |

## API 示例

所有接口需携带 `X-API-Key`（默认开发密钥 `dev-key`，可用 `LLM_GATEWAY_AUTH_ENABLED=false` 关闭）。

```bash
KEY="X-API-Key: dev-key"
JSON="Content-Type: application/json"
```

### 1. Streaming 与取消

```bash
# 流式（SSE）：delta → usage → done；响应头 X-Request-ID
curl -N -H "$KEY" -H "$JSON" \
  -d '{"logical_model":"demo-chat","messages":[{"role":"user","content":"hi"}],"trace_id":"s-1"}' \
  http://127.0.0.1:8000/stream
# event: delta / data: {"type":"delta","data":{"delta":"hello "}}
# event: usage / event: done

# 思考模型：先 reasoning_delta 再 delta（thinking:required 会按能力路由到 deepseek-reasoner）
curl -N -H "$KEY" -H "$JSON" \
  -d '{"logical_model":"deepseek-reasoner","messages":[{"role":"user","content":"1+1=?"}]}' \
  http://127.0.0.1:8000/stream

# Run 生命周期：创建（202）→ 订阅（SSE，可断线重连）→ 取消（协作式）
RUN_ID=$(curl -s -X POST -H "$KEY" -H "$JSON" \
  -d '{"logical_model":"demo-chat","messages":[{"role":"user","content":"hi"}]}' \
  http://127.0.0.1:8000/runs | python3 -c "import sys,json;print(json.load(sys.stdin)['run_id'])")
curl -N -H "$KEY" http://127.0.0.1:8000/runs/$RUN_ID/events            # run.started → text.delta* → run.completed
curl -N -H "$KEY" -H "Last-Event-ID: 3" http://127.0.0.1:8000/runs/$RUN_ID/events   # 断线重连：从 seq>3 重放
curl -s -X POST -H "$KEY" http://127.0.0.1:8000/runs/$RUN_ID/cancel    # → run.cancelled（唯一终态）

# 流式 checkpoint（需 LLM_GATEWAY_STREAM_CHECKPOINT_ENABLED=true）
curl -sN -H "$KEY" -H "$JSON" \
  -d '{"logical_model":"demo-chat","messages":[{"role":"user","content":"hi"}],"trace_id":"ck-1"}' \
  http://127.0.0.1:8000/stream
curl -s -H "$KEY" http://127.0.0.1:8000/streams/ck-1/checkpoint   # {"status":"success","content":"..."}
```

### 2. Structured Output

```bash
# 请求带 JSON Schema → 返回后本地再校验（双层保证）+ Repair Loop
curl -s -H "$KEY" -H "$JSON" -d '{
  "logical_model":"demo-chat",
  "messages":[{"role":"user","content":"判断这个请求该搜索还是结束"}],
  "json_schema":{
    "type":"object",
    "properties":{
      "action":{"type":"string","enum":["search_docs","finish"]},
      "query":{"type":["string","null"]},
      "answer":{"type":["string","null"]}
    },
    "required":["action","query","answer"],
    "additionalProperties":false
  }
}' http://127.0.0.1:8000/chat
# 响应：validation_status = "ok"（首次过）或 "ok_after_repair"（反喂修复后过）
# ⚠ 用 demo-chat（fake 假模型）会返回文本 → 触发的是失败路径（schema_validation_failed）；
#   接真实模型（glm-4-flash 等）且输出合法时才会看到 ok / ok_after_repair。

# 校验失败场景（模型输出不合法 → 稳定错误码，输出不会进入 Agent Loop）
# {"error":{"code":"schema_validation_failed","type":"invalid_request_error",...}}
```

### 3. 模型路由与 Fallback

> 以下示例假设 `.env` 已配置真实密钥（DEEPSEEK_API_KEY / ZHIPU_API_KEY），否则会报
> `adapter_unavailable` 或 `no healthy channel`——这正是"密钥没配"的预期表现。

```bash
# 点名模型：requested_model（请求的）与 resolved_model（实际使用的）双保留
curl -s -H "$KEY" -H "$JSON" \
  -d '{"logical_model":"deepseek-chat","messages":[{"role":"user","content":"hi"}]}' \
  http://127.0.0.1:8000/chat
# → requested_model:"deepseek-chat" / resolved_model:"deepseek-chat"（可用时不会被"更便宜"替换）

# 能力路由：图像请求点名文本模型 → 自动路由到 glm-4v-plus（模态不匹配）
curl -s -H "$KEY" -H "$JSON" -d '{
  "logical_model":"deepseek-chat",
  "messages":[{"role":"user","content":[
     {"type":"image_url","image_url":{"url":"https://example.com/x.png"}},
     {"type":"text","text":"图里有什么"}]}]
}' http://127.0.0.1:8000/chat

# thinking 需求 → 路由到思考模型；pinned 锁定 → 不满足约束直接报错
curl -s -H "$KEY" -H "$JSON" \
  -d '{"logical_model":"deepseek-chat","messages":[{"role":"user","content":"推理"}],"thinking":"required"}' \
  http://127.0.0.1:8000/chat      # → resolved_model:"deepseek-reasoner"
curl -s -H "$KEY" -H "$JSON" \
  -d '{"logical_model":"deepseek-chat","messages":[{"role":"user","content":"hi"}],"thinking":"required","pinned":true}' \
  http://127.0.0.1:8000/chat      # → no_compatible_model（pinned 不重新路由）

# 一逻辑模型多路由（smart-chat：glm-4-flash×3 + deepseek-chat×1 加权轮询）
curl -s -H "$KEY" -H "$JSON" \
  -d '{"logical_model":"smart-chat","messages":[{"role":"user","content":"hi"}]}' \
  http://127.0.0.1:8000/chat

# 主通道失败自动 fallback：响应里的 fallback_from 标记（如 "fake/fast-chat"），Trace 可查
curl -s -H "$KEY" http://127.0.0.1:8000/models   # 看每个模型的 healthy / 通道档案
curl -s -X POST -H "$KEY" http://127.0.0.1:8000/health/check/deepseek-chat   # 主动探测单模型
```

### 4. Prompt Bundle

```bash
# 种子模板（gateway.example.yaml 的 kb-qa@2.1.0）直接用于调用
curl -s -H "$KEY" -H "$JSON" \
  -d '{"logical_model":"demo-chat","messages":[],
       "prompt_ref":{"name":"kb-qa","version":"2.1.0",
                     "variables":{"instruction":"总结","context":"资料A"}}}' \
  http://127.0.0.1:8000/chat

# 缺变量 → missing_prompt_variable（渲染前 Schema 校验，不进上游）
curl -s -H "$KEY" -H "$JSON" \
  -d '{"logical_model":"demo-chat","messages":[],
       "prompt_ref":{"name":"kb-qa","version":"2.1.0","variables":{}}}' \
  http://127.0.0.1:8000/chat

# 持久化管理：建版本（自动递增）→ 查 → 渲染 → 列表
curl -s -X POST -H "$KEY" -H "$JSON" -d '{
  "name":"qa",
  "system_template":"你是问答助手。依据 {{doc}} 回答。",
  "input_schema":{"type":"object","properties":{"doc":{"type":"string"}},"required":["doc"]},
  "changelog":"初版"
}' http://127.0.0.1:8000/prompts                       # → {"name":"qa","version":"1","status":"active"}
curl -s -H "$KEY" http://127.0.0.1:8000/prompts/qa     # active 版本内容
curl -s -X POST -H "$KEY" -H "$JSON" \
  -d '{"variables":{"doc":"用户手册"}}' http://127.0.0.1:8000/prompts/qa/render   # 渲染 + hash
curl -s -H "$KEY" http://127.0.0.1:8000/prompts         # 版本列表（含 is_active）

# 再发一版（activate 自动切换 active 指针）
curl -s -X POST -H "$KEY" -H "$JSON" \
  -d '{"name":"qa","system_template":"v2: {{doc}}"}' http://127.0.0.1:8000/prompts   # → version 2
```

### 5. 资源治理与观测闭环

```bash
# Trace 调用链：模型 / Prompt 版本 / Token(含 reasoning) / Cost / TTFT / Latency / attempts / fallback / 错误码
curl -s -H "$KEY" "http://127.0.0.1:8000/trace?trace_id=s-1"

# 成本：调用响应里 usage + cost；/health 聚合指标
curl -s -H "$KEY" -H "$JSON" \
  -d '{"logical_model":"deepseek-chat","messages":[{"role":"user","content":"hi"}],"trace_id":"cost-1"}' \
  http://127.0.0.1:8000/chat
curl -s http://127.0.0.1:8000/health    # {"status":"ok","models":N,"metrics":{"calls","total_cost","failed",...}}

# 限流 429 → Retry-After；所有响应带 X-Request-ID（透传上游，链路定位）
curl -s -D - -H "$KEY" -H "$JSON" \
  -d '{"logical_model":"demo-chat","messages":[{"role":"user","content":"hi"}]}' \
  http://127.0.0.1:8000/chat | grep -i "x-request-id"
# 429 时：HTTP/1.1 429 + Retry-After: 1 + {"error":{"type":"rate_limit_error","code":"rate_limited",...}}

# 健康闭环：/models 的 healthy 字段 + 按需探测
curl -s -H "$KEY" http://127.0.0.1:8000/models | python3 -c "import sys,json;[print(m['logical_model'],m['healthy']) for m in json.load(sys.stdin)['models']]"
curl -s -X POST -H "$KEY" http://127.0.0.1:8000/health/check/glm-4-flash
```

## Docker 里的 API Key 配置（路由失败的常见原因）

**症状**：`docker compose up` 后调用 `/chat` 报 `no_compatible_model` / `adapter_unavailable`（"failed routing"）。
**根因**：容器里没有任何供应商密钥 —— 宿主机 `.env` 不会自动进容器，真实 provider 的 Adapter 一个都没注册，路由自然失败（`fake` 演示模型除外）。

**配置方法（三选一）**：

```bash
# 方式一（推荐）：项目根先有 .env，compose 自动插值注入容器
cp .env.example .env   # 填入 DEEPSEEK_API_KEY / ZHIPU_API_KEY 等
docker compose up --build

# 方式二：shell 环境变量
export DEEPSEEK_API_KEY=sk-xxx
export ZHIPU_API_KEY=xxx.yyy
docker compose up --build

# 方式三：docker run 直接传
docker run -p 8000:8000 -e DEEPSEEK_API_KEY=sk-xxx -e ZHIPU_API_KEY=xxx.yyy llm-gateway
```

`docker-compose.yml` 的 `environment` 段已预留三个变量（`${VAR:-}` 缺省为空，不配就不可路由，不会误伤）。

**验证**：

```bash
# 1. fake 演示模型始终可用（验证链路本身）
curl -H "X-API-Key: dev-key" -H "Content-Type: application/json" \
  -d '{"logical_model":"demo-chat","messages":[{"role":"user","content":"hi"}]}' \
  http://127.0.0.1:8000/chat

# 2. 逐个探测真实模型连通性（new-api"测试渠道"语义）
curl -X POST -H "X-API-Key: dev-key" http://127.0.0.1:8000/health/check/glm-4-flash
# {"healthy": true} → 密钥有效；{"healthy": false} → 密钥错误/上游不可达；{"reason":"adapter_unavailable..."} → 密钥没传进容器

# 3. /models 的 healthy 字段可直接看每个模型的探测结果
curl -H "X-API-Key: dev-key" http://127.0.0.1:8000/models
```

> 注意：容器内健康探测默认开启（每 30s 打一次真实上游）。测试环境不想打真实 API，可加环境变量 `LLM_GATEWAY_HEALTH_PROBE_ENABLED=false`（compose 里已留注释）。

## 前端控制台（/ui）

网关自带一个零依赖的单页控制台（浏览器打开 **http://127.0.0.1:8000/ui/**，`/` 自动跳转），用于可视化演示课程五主题：

| 页签 | 内容 |
|---|---|
| 💬 聊天演示 | 多 x-api-key 切换（默认 `dev-key` / `app-a` / `app-b`）、模型/思考模式选择、Prompt 模板选择 + **渲染预览**、**Streaming/Blocking 切换**、结构化输出开关（JSON Schema 编辑器）、**图片上传**（路由到视觉模型）、发送/取消（Streaming 可中途取消） |
| 🧪 场景演示 | 一键运行并可视化五个主题：① Streaming 与取消 ② Structured Output（双层校验/修复路径）③ 模型路由与 Fallback（图像→视觉、thinking→推理、pinned 报错，requested vs resolved）④ Prompt Bundle（创建+渲染+用其调用）⑤ 资源治理与观测（一组请求 → Trace/用量聚合/健康探测） |
| 💰 用量计费 | 按 x-api-key（调用方指纹，前端映射回 key 名）与按上游渠道+模型聚合的请求数/成本/Tokens/延迟/失败，成本条形图 |
| 📜 网关日志 | 每条请求：时间/调用方/请求模型/实际模型/渠道/降级(fallback_from)/重试/延迟/成本/状态/错误码 |

> 数据源均为真实网关接口（`/admin/api_keys`、`/admin/usage/summary`、`/admin/logs`、`/trace`、`/stream`、`/chat` 等），前端仅做展示。

**多应用模拟**：三个 key 在 `LLM_GATEWAY_API_KEYS` 配置（默认 `["dev-key","app-a","app-b"]`，`.env` 里有示例）。用量页按 key 指纹区分、日志页按 key 归因；密钥本身不落库，只存 SHA-256 短指纹。

## 作业验收对照（第一周：LLM 统一模型调用服务）

> 选型：`deepseek-v4-pro` → **OpenAI Responses API**（`kind: responses`）；`deepseek-chat-anthropic` → **Anthropic Messages API**（`kind: anthropic`）——两种不同协议，统一抽象层按 `model` 字段动态路由。

| 核心要求 | 实现位置 | 可验证证据 |
|---|---|---|
| 统一抽象层 + 适配器模式 + 按 model 动态路由 | `services/adapters.py`（ProviderAdapter/OpenAICompatible/OpenAIResponses/Anthropic/Fake）· `api/deps.py`（ProviderFactory）· `services/router.py`（能力路由） | `tests/test_responses.py`（两种协议翻译）、`test_anthropic.py`、`test_router.py` |
| 流式输出（stream=true / SSE 逐块） | `/stream` + `StreamingExecutor`（reasoning_delta→delta→usage→done 单一终态） | `tests/test_streaming.py`；curl：`curl -N .../stream` |
| 结构化输出（response_format 约束） | `/chat` `json_schema` → 上游约束 + 本地三层校验 + 有界修复 | `tests/test_structured.py`、`test_gateway.py`；curl：`json_schema` 请求 |
| 提示词版本管理（存储/变量替换/版本引用） | `services/prompts.py`（PromptRepository SQLite 持久化 + 自动版本 + activate）· `/prompts` 管理接口 · `prompt_ref` | `tests/test_prompts_api.py`；curl：`POST /prompts` → `/render` → `/chat` 带 `prompt_ref` |
| 可观测性（Token 分类 + 延迟 + 首 Token 延迟） | `services/usage.py`（input/output/cached/reasoning 分项 + TTFT/latency）· `/trace`、`/admin/usage/summary` | `tests/test_usage.py`、`test_admin.py` |
| 韧性基础：统一错误码 | `core/errors.py`（稳定错误码 + OpenAI 错误形状） | `tests/test_api.py`（错误形状）、`test_checkpoint.py` |
| 韧性基础：指数退避重试（≤3 次） | `services/gateway.py`（BackoffPolicy：max 3 + 退避 + jitter，关闭 SDK 隐式重试） | `tests/test_retry.py` |
| 韧性基础：按模型独立限流（超限 429） | `core/ratelimit.py`（ModelRateLimiter 按 model 分桶）+ `LLM_GATEWAY_MODEL_RATE_RPM` | `tests/test_responses.py::test_model_rate_limiter_per_model` |

**一键验证脚本**（覆盖六大功能点：流式/结构化/模板/可观测/重试/限流）：

```bash
# 先启动服务
uvicorn app.main:app
# 另开终端运行（建议服务端开启按模型限流以验证 429）：
LLM_GATEWAY_MODEL_RATE_RPM=60 uvicorn app.main:app &   # 限流演示模式
./scripts/verify.sh
# 输出：每项 ✅/❌/⚠️ + 汇总 PASS/FAIL + pytest 回归
```

## 运行测试

```bash
source .venv/bin/activate
cd llm-gateway
pytest -q            # 162 passed
```

测试要点（对应架构文档第九节）：

- `test_sse.py`：SSE 编码 6 项矩阵 + 拆包/粘包恢复
- `test_registry.py`：能力/模态/上下文/思考/熔断过滤与拒绝原因
- `test_retry.py`：有界重试、退避、fallback、黑名单错误不重试
- `test_streaming.py`：单一终态、首内容后不换模型、思考阶段前可 fallback
- `test_gateway.py`：验收场景 1-6 + 三维路由 + 截断 + 上下文溢出 + 跨维度冲突
- `test_api.py`：鉴权、平台协议 /chat、SSE、Run 生命周期、Trace、管理接口

## 三条不变量（验收）

1. 未通过 Schema 校验的输出不能进入 Agent Loop → `StructuredOutputService` + `validation_status`
2. 流已输出首块后不能切换模型重新生成 → `StreamingExecutor.has_first_content_delta`
3. 主/备模型走同一份请求/响应/错误协议 → 统一领域模型 `GatewayRequest/GatewayResult/GatewayError`

## 调用分层：客户端协议 ≠ 上游格式

```
┌─ 客户端接入层（App → Gateway，唯一入口）────────────────────┐
│  /chat    平台自有协议：逻辑模型名 + Prompt 模板 + 需求声明    │
│  /stream  平台协议流式（SSE）                                │
└──────────────┬───────────────────────────────────────────────┘
               ▼ 统一归一化为内部领域模型 GatewayRequest
┌─ 路由与治理层（能力/模态/思考/上下文/健康 + 重试/fallback/记账）┐
└──────────────┬───────────────────────────────────────────────┘
               ▼ 按 kind 翻译成对应上游协议
┌─ 上游适配层（Gateway → Provider，kind 决定格式）─────────────┐
│  kind: openai      OpenAICompatibleAdapter（DeepSeek/智谱…）  │
│  kind: anthropic   AnthropicAdapter（DeepSeek-Anthropic 等） │
│  kind: fake        FakeAdapter（离线演示/测试）               │
└──────────────────────────────────────────────────────────────┘
```

- **应用调用本网关**：只走客户端接入层 `/chat`（平台自有协议）。
- **本网关调用上游**：才需要按端点类型区分格式——`gateway.example.yaml` 里 `providers.kind`（openai / anthropic / fake）只作用于上游适配层，客户端完全无感知。
- **上游双通道**：同一个 DeepSeek 模型同时挂 `kind: openai` + `kind: anthropic` 两个上游通道，互为冗余（一个挂了走另一个）；客户端完全无感知，仍只调 `/chat`。

## API Key 与调用方标识

`X-API-Key` 是**网关侧的应用接入密钥**（配置于 `LLM_GATEWAY_API_KEYS`）。网关只保存其
SHA-256 短指纹（`client_fingerprint`）写入每次调用记录（`/trace`、`/admin/logs` 可见），用于按应用归因。
本实现为"共享密钥列表 + 指纹标识"；多租户独立额度/计费（类 new-api 令牌体系）不在当前范围。

## 设计模式速览

Adapter（ProviderAdapter）· Factory（ProviderFactory）· Strategy（路由/退避/估算/修复）
· Facade（GatewayService）· Template Method（Executor）· Repository（UsageRepository）
· Registry（ModelRegistry/PromptBundleRegistry）· CoR（过滤链/错误分类）· State（取消状态机）
· Memento（Event Store 重放 + Checkpoint）· Observer（StreamEvent → SSE）· DI（main.py）
