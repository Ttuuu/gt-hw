# 作业六：用 Docker Compose 部署并验收 PI Agent

## 作业目标与当前范围

本目录用 Docker Compose 运行四个服务。启动依赖顺序为：

```text
gateway -> agent -> prometheus -> grafana
```

运行时调用与抓取关系为：

```text
Grafana --查询--> Prometheus --抓取--> Agent /metrics
                                \-----> Gateway /metrics/
Agent --调用--> Gateway --转发--> 上游模型 API
```

模型调用链为：

```text
Agent / 验收请求
    |
    | Authorization: Bearer LITELLM_MASTER_KEY
    v
本地 LiteLLM gateway
    |
    | Authorization: Bearer UPSTREAM_API_KEY
    v
OpenAI 兼容的上游模型 API
```

当前已实现全部四个服务：`gateway`、`agent`、`prometheus`、`grafana`。Compose 按 `gateway -> agent -> prometheus -> grafana` 的健康检查顺序启动，已完成一次 `docker compose down` 后重建启动的链路复验；验收截图已保存在 `screenshots/` 目录并列入本文。

## 当前目录

| 文件 | 说明 |
| --- | --- |
| `docker-compose.yml` | 定义四个服务、健康检查依赖、端口映射和三个数据卷 |
| `litellm-config.yaml` | LiteLLM 逻辑模型与 Prometheus 指标配置 |
| `agent/package.json` | PI Agent 依赖与启动脚本，固定 PI 0.87.1 |
| `agent/package-lock.json` | Agent 依赖锁文件，Docker 构建使用 `npm ci` |
| `agent/Dockerfile` | Agent 镜像构建文件，先装依赖再复制源码 |
| `agent/src/server.mjs` | PI Agent HTTP 服务、运行持久化与 Prometheus 指标 |
| `agent/.dockerignore` | 排除宿主机 `node_modules`、运行数据和本地环境文件 |
| `prometheus/prometheus.yml` | 三个抓取任务，网关抓取路径为 `/metrics/` 并使用 Bearer Token 文件 |
| `grafana/provisioning/datasources/prometheus.yml` | 自动配置 Prometheus 数据源 |
| `grafana/provisioning/dashboards/dashboards.yml` | 自动加载 Dashboard JSON |
| `grafana/dashboards/chapter6-overview.json` | 7 个面板：网关 LLM 请求数/来源/耗时、Token 总量、Agent 运行数/耗时/状态趋势 |
| `screenshots/` | 本轮真实验收截图：入口健康检查、网关指标、Agent 请求前后、Grafana Dashboard 和重建复验 |
| `.env.example` | 提交用环境变量模板，不包含真实密钥 |
| `.env` | 本地运行配置，已被 `.gitignore` 和 `.dockerignore` 排除 |
| `.gitignore` | 防止提交本地密钥、日志、依赖目录和 Agent 运行数据 |
| `.dockerignore` | 根构建上下文排除密钥和非构建产物 |
| `README.md` | 架构、配置、启动与验收说明 |
| `check.md` | 已确认的验收记录、交付与凭据自检和截图索引 |

## 依赖与镜像版本

| 组件 | 版本 / 镜像 |
| --- | --- |
| Agent 基础镜像 | `node:24-bookworm-slim`（满足 Node ≥ 22.19） |
| PI Agent 核心 | `@earendil-works/pi-agent-core@0.87.1` |
| PI AI 适配 | `@earendil-works/pi-ai@0.87.1` |
| Agent 指标客户端 | `prom-client@15.1.3` |
| LiteLLM 网关 | `ghcr.io/berriai/litellm:1.94.0` |
| Prometheus | `prom/prometheus:v3.1.0` |
| Grafana | `grafana/grafana:11.4.0` |

## 网关设计

### 模型路由

`litellm-config.yaml` 对外只暴露一个逻辑模型名 `deepseek-flash`。调用方始终使用该逻辑名，不直接感知上游厂商和真实模型 ID。

上游配置从环境变量读取：

```yaml
model_list:
  - model_name: deepseek-flash
    litellm_params:
      model: os.environ/UPSTREAM_MODEL
      api_base: os.environ/UPSTREAM_BASE_URL
      api_key: os.environ/UPSTREAM_API_KEY
```

`UPSTREAM_MODEL` 面向 LiteLLM 的 OpenAI 兼容适配器，必须包含 `openai/` 前缀。例如上游模型 ID 是 `deepseek-ai/DeepSeek-V4-Flash` 时，应配置为：

```text
UPSTREAM_MODEL=openai/deepseek-ai/DeepSeek-V4-Flash
```

如果缺少 `openai/` 前缀，LiteLLM 可能无法识别模型部署，并返回“没有可用部署”的错误。

### 环境变量

| 变量 | 使用方 | 作用 |
| --- | --- | --- |
| `GATEWAY_PORT` | Compose 端口映射 | 网关在宿主机 `127.0.0.1` 上发布的端口，容器内端口固定为 `4000` |
| `LITELLM_MASTER_KEY` | Agent、Prometheus、验收请求 | 调用本地网关的凭证，由本地随机生成 |
| `UPSTREAM_MODEL` | LiteLLM | 带 `openai/` 适配器前缀的上游模型标识 |
| `UPSTREAM_BASE_URL` | LiteLLM | 上游 OpenAI 兼容接口地址 |
| `UPSTREAM_API_KEY` | LiteLLM | 上游模型厂商 API Key，仅注入 `gateway` 容器 |

`LITELLM_MASTER_KEY` 是本地网关管理凭证，不需要向模型厂商申请。真实 `.env` 不提交到版本库，也不复制到镜像构建上下文。

### Prometheus 指标

网关在 `litellm_settings` 中启用 `prometheus` 回调，并要求读取指标时携带网关 Bearer Token：

```yaml
litellm_settings:
  callbacks: ["prometheus"]
  require_auth_for_metrics_endpoint: true
```

LiteLLM 1.94.0 的 `/metrics` 可能返回 `307 Temporary Redirect` 到 `/metrics/`。重定向响应本身没有正文，因此：

- 人工验收时应使用 `/metrics/`，或给 `curl` 加 `-L`。
- 后续 Prometheus 抓取配置应显式设置 `metrics_path: /metrics/`。
- 只看 HTTP 状态为 `200` 不足以证明指标有效，必须确认响应中出现 `litellm_*` 指标。

当前网关可产生请求数、Token 用量、耗时和成本等指标。常用指标族包括：

| 指标族 | 含义 |
| --- | --- |
| `litellm_proxy_*` | 网关请求数、失败请求数、请求耗时等代理指标 |
| `litellm_*tokens*` | 输入、输出和总 Token 用量 |
| `litellm_spend_metric` | 调用成本或消费金额 |

不同版本可能为 Prometheus Counter 自动添加 `_total` 后缀，最终名称以 `/metrics/` 实际输出为准。

## PI Agent 设计

### 运行方式

`agent` 是一个裁剪后的独立 PI Agent HTTP 服务，不依赖课程完整平台、发布系统或检索服务。它直接使用：

- `@earendil-works/pi-agent-core@0.87.1` 的 `runAgentLoop`
- `@earendil-works/pi-ai@0.87.1` 的 Provider、模型注册与 OpenAI-compatible 适配
- `prom-client@15.1.3` 暴露 Prometheus 文本指标

服务监听容器内 `0.0.0.0:8080`，宿主机默认映射到 `127.0.0.1:8080`。每次 `POST /v1/runs` 在请求内同步执行一次 PI Agent Loop，模型调用只通过：

```text
GATEWAY_BASE_URL=http://gateway:4000
GATEWAY_API_KEY=${LITELLM_MASTER_KEY}
GATEWAY_MODEL_ID=deepseek-flash
```

Agent 不接触 `UPSTREAM_API_KEY`，也不直接访问上游模型厂商。

### 接口

| 方法与路径 | 作用 |
| --- | --- |
| `GET /health` | 健康检查，返回 HTTP 200 和至少 `{"status":"ok"}` |
| `POST /v1/runs` | 接收 `input` 与 `tenant`，同步执行并返回 `run_id`、`status`、`output` |
| `GET /v1/runs/{run_id}` | 查询运行结果，支持服务重启后从数据卷读取 |
| `GET /metrics` | Prometheus 文本格式指标 |

`POST /v1/runs` 成功返回 HTTP 200 和 `status: "completed"`；模型调用失败或超时返回 HTTP 500 和 `status: "failed"`，同时保留 `run_id` 便于查询。请求缺少 `input`、`tenant` 或 JSON 非法时返回 HTTP 400。

运行记录以 JSON 文件保存到容器内 `/app/data/runs`，由 Compose 命名卷 `agent-data` 持久化，容器重建后不会丢失。

### Agent 指标

| 指标 | 类型 | 标签 | 含义 |
| --- | --- | --- | --- |
| `agent_runs_total` | Counter | `status`、`tenant` | 已完成或失败的 Agent 运行总数 |
| `agent_run_duration_ms` | Histogram | `tenant` | 单次 Agent 运行耗时，单位毫秒 |

耗时 Histogram 使用毫秒桶，且只统计已结束的运行。服务同时通过 `collectDefaultMetrics` 暴露 Node.js 进程级默认指标。

### 环境变量

| 变量 | 默认值 | 作用 |
| --- | --- | --- |
| `AGENT_PORT` | `8080` | 宿主机发布端口，容器内固定监听 `8080` |
| `AGENT_MODEL_ID` | `deepseek-flash` | 请求网关时使用的逻辑模型名 |
| `AGENT_TIMEOUT_MS` | `60000` | 单次 Agent 运行超时时间 |
| `AGENT_MAX_TOKENS` | `1024` | 单次模型调用最大输出 Token 数 |

以上变量均可在 `.env` 中覆盖；未配置时使用默认值。

## Prometheus 设计

`prometheus` 使用官方镜像 `prom/prometheus:v3.1.0`，宿主机默认端口 `9090`，容器内端口 `9090`。它只依赖 `agent` 健康，因此启动顺序自然形成 `gateway -> agent -> prometheus -> grafana`。

三个抓取任务均使用 `15s` 间隔：

| Job | 目标 | 指标路径 | 鉴权 |
| --- | --- | --- | --- |
| `gateway` | `gateway:4000` | `/metrics/` | `bearer_token_file: /tmp/gateway-token` |
| `agent` | `agent:8080` | `/metrics` | 无 |
| `prometheus` | `localhost:9090` | `/metrics` | 无 |

网关 Token 文件不在仓库中静态保存。Compose 把 `LITELLM_MASTER_KEY` 注入 Prometheus 容器的 `GATEWAY_TOKEN`，容器启动时以 `umask 077` 写入 `/tmp/gateway-token`，再 `exec /bin/prometheus` 启动主进程；Prometheus 运行用户为 `nobody`，对该文件有读权限。这样 `prometheus.yml` 和 Git 仓库里都不出现明文密钥。

Prometheus 数据目录 `/prometheus` 使用命名卷 `prometheus-data` 持久化；健康检查访问 `/-/healthy`；日志默认输出到 stdout/stderr。

## Grafana 设计

`grafana` 使用官方镜像 `grafana/grafana:11.4.0`，通过环境变量设置：

```text
GF_SERVER_HTTP_ADDR=0.0.0.0
GF_SERVER_HTTP_PORT=8765
GF_SECURITY_ADMIN_USER=admin
GF_SECURITY_ADMIN_PASSWORD=${GRAFANA_ADMIN_PASSWORD}
```

宿主机默认映射 `127.0.0.1:8765 -> 8765`，健康检查访问 `/api/health`，`/var/lib/grafana` 使用命名卷 `grafana-data` 持久化。

Provisioning 自动完成两件事：

- 数据源 `Prometheus`，UID 为 `chapter6-prometheus`，地址 `http://prometheus:9090`，设为默认数据源且不可在 UI 修改。
- Dashboard `Chapter 6 - Gateway & Agent`，UID 为 `chapter6-overview`，包含 7 个面板：
  - `Gateway LLM 请求总数`：`sum(litellm_requests_metric_total)`
  - `Gateway Token 总量`：`sum(litellm_total_tokens_metric_total)`
  - `Agent 运行总数`：`sum(agent_runs_total)`
  - `Agent 平均耗时 (ms)`：`sum(agent_run_duration_ms_sum) / clamp_min(sum(agent_run_duration_ms_count), 1)`
  - `Agent 运行状态趋势`：`sum by (status) (agent_runs_total)`
  - `Gateway LLM 请求来源`：`sum by (user_agent) (litellm_requests_metric_total)`
  - `Gateway 平均耗时 (ms)`：`1000 * sum(litellm_request_total_latency_metric_sum) / clamp_min(sum(litellm_request_total_latency_metric_count), 1)`

网关请求数和来源面板使用 `litellm_requests_metric_total`，只统计模型调用，不把 `/metrics/` 抓取和 `/v1/models` 探测计入模型请求。`user_agent` 标签可以把 Trae（`hertz`）、PI Agent（`pi ...`）和 curl 等来源区分开。

## Compose 编排与工程优化

宿主机端口全部绑定在 `127.0.0.1`：

| 服务 | 容器内端口 | 宿主机默认端口 | 依赖 |
| --- | ---: | ---: | --- |
| `gateway` | 4000 | `GATEWAY_PORT=4000` | 无 |
| `agent` | 8080 | `AGENT_PORT=8080` | `gateway` healthy |
| `prometheus` | 9090 | `PROMETHEUS_PORT=9090` | `agent` healthy |
| `grafana` | 8765 | `GRAFANA_PORT=8765` | `prometheus` healthy |

工程优化已落在 `agent/Dockerfile` 和 `agent/.dockerignore`，本实现落实三项：

- 使用非 root 用户 `USER node` 运行 Agent。
- 先复制 `package.json`、`package-lock.json` 并执行 `npm ci`，再复制 `src`，依赖层可复用构建缓存。
- `agent/.dockerignore` 排除宿主机 `node_modules`、运行数据、`.env` 和日志，缩小构建上下文并避免把本机依赖带进镜像。

对应 Dockerfile 关键片段：

```dockerfile
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund

COPY src ./src

RUN mkdir -p /app/data && chown -R node:node /app
USER node
```

实际效果：`agent` 容器内 `id` 为 `uid=1000(node)`；重复构建日志中依赖安装层显示 `CACHED`；`docker compose images` 显示自建 `chapter6-agent:latest` 镜像约 `444 MB`。

Compose 使用三个命名卷：`agent-data`、`prometheus-data`、`grafana-data`。`docker compose down` 不带 `-v` 时保留这些卷。

## 启动

在本目录执行：

```bash
cp .env.example .env
```

编辑 `.env`，填写：

- 本地随机生成的 `LITELLM_MASTER_KEY`
- 可用的 `UPSTREAM_MODEL`
- 对应的 `UPSTREAM_BASE_URL`
- 真实的上游 `UPSTREAM_API_KEY`
- `GRAFANA_ADMIN_PASSWORD`

校验 Compose 配置并启动：

```bash
docker compose config --quiet
docker compose up -d --build
docker compose ps
```

首次启动会构建 `agent` 镜像并按健康检查顺序启动四个服务：

```text
gateway -> agent -> prometheus -> grafana
```

如果修改了 `.env`、`litellm-config.yaml` 或 Agent 源码，需要重新构建并重建对应容器，单纯 `restart` 不会更新镜像或重新注入环境变量：

```bash
docker compose up -d --force-recreate gateway
docker compose up -d --build --force-recreate agent
```

## 模块 B 验收

以下命令均在仓库当前作业目录执行，模型调用前先确认网关已通过模块 A 验收。

### 1. 健康检查

```bash
curl -fsS "http://127.0.0.1:${AGENT_PORT:-8080}/health"
```

预期 HTTP 200，响应至少包含 `"status":"ok"`。

### 2. 提交一次 Agent 运行

```bash
RESP=$(curl -fsS \
  "http://127.0.0.1:${AGENT_PORT:-8080}/v1/runs" \
  -H 'Content-Type: application/json' \
  -d '{"input":"用一句话说明什么是幂等","tenant":"demo"}')

echo "$RESP"

RUN_ID=$(printf '%s' "$RESP" | node -pe 'JSON.parse(require("fs").readFileSync(0,"utf8")).run_id')
echo "$RUN_ID"
```

预期返回 HTTP 200，`status` 为 `completed`，`output` 非空。

### 3. 查询运行记录

```bash
curl -fsS "http://127.0.0.1:${AGENT_PORT:-8080}/v1/runs/${RUN_ID}"
```

预期返回同一条运行记录。重建 Agent 容器后再次查询仍应可读。

### 4. 查看 Agent 指标

```bash
curl -fsS "http://127.0.0.1:${AGENT_PORT:-8080}/metrics" \
  | grep -E '^(agent_runs_total|agent_run_duration_ms_(bucket|sum|count))'
```

成功运行后至少应看到：

```text
agent_runs_total{status="completed",tenant="demo"} 1
agent_run_duration_ms_count{tenant="demo"} 1
```

指标标签顺序以实际输出为准，关键是 `agent_runs_total` 按 `status` 和 `tenant` 区分，且耗时 Histogram 的 `sum`、`count` 已增加。

### 5. 检查 Agent 凭据隔离

只输出变量是否存在，不打印变量值：

```bash
docker compose exec agent node -e 'console.log({gatewayBaseUrl:process.env.GATEWAY_BASE_URL,hasGatewayKey:Boolean(process.env.GATEWAY_API_KEY),hasUpstreamKey:Boolean(process.env.UPSTREAM_API_KEY)})'
```

预期 `hasGatewayKey` 为 `true`、`hasUpstreamKey` 为 `false`。

### 6. 检查网关确实收到调用

```bash
set -a
source .env
set +a

curl -fsSL \
  -H "Authorization: Bearer ${LITELLM_MASTER_KEY}" \
  "http://127.0.0.1:${GATEWAY_PORT:-4000}/metrics/" \
  | grep '^litellm_' | head -20
```

调用 Agent 后应能在网关指标中看到真实的 `litellm_*` 数据。

## 模块 C/D 验收

### 1. 检查四个服务与宿主机入口

```bash
docker compose ps

curl -fsS http://127.0.0.1:4000/health/liveliness
curl -fsS http://127.0.0.1:8080/health
curl -fsS http://127.0.0.1:9090/-/healthy
curl -fsS http://127.0.0.1:8765/api/health
```

预期四个容器均为 `healthy`，四个探针均返回 HTTP 200。

### 2. 检查三个 Prometheus 抓取任务

```bash
curl -fsS http://127.0.0.1:9090/api/v1/targets \
  | node -e 'const d=JSON.parse(require("fs").readFileSync(0,"utf8")); for (const t of d.data.activeTargets) console.log(t.labels.job, t.health, t.scrapeUrl)'
```

预期输出：

```text
agent up http://agent:8080/metrics
gateway up http://gateway:4000/metrics/
prometheus up http://localhost:9090/metrics
```

### 3. 检查 Grafana 数据源和 Dashboard

```bash
set -a
source .env
set +a

curl -fsS -u "admin:${GRAFANA_ADMIN_PASSWORD}" \
  'http://127.0.0.1:8765/api/search?type=dash-db'

curl -fsS -u "admin:${GRAFANA_ADMIN_PASSWORD}" \
  'http://127.0.0.1:8765/api/dashboards/uid/chapter6-overview' \
  | node -e 'const d=JSON.parse(require("fs").readFileSync(0,"utf8")); console.log(d.dashboard.title, d.dashboard.panels.length)'
```

预期 Dashboard 自动加载，包含至少 4 个面板；本实现为 7 个面板。打开 `http://127.0.0.1:8765` 后使用 `admin` 和 `.env` 中的 `GRAFANA_ADMIN_PASSWORD` 登录，可查看各面板数据。

### 4. 按作业顺序验证端到端计数增长

先记录基线：

```bash
curl -fsS --get http://127.0.0.1:9090/api/v1/query \
  --data-urlencode 'query=sum(litellm_proxy_total_requests_metric_total)'

curl -fsS --get http://127.0.0.1:9090/api/v1/query \
  --data-urlencode 'query=sum(agent_runs_total)'
```

再发送一次 `模块 B 验收` 中的 `POST /v1/runs`，等待最多 60 秒（抓取间隔 15 秒）后重新查询上述两条 PromQL，两个计数都应高于基线。

### 5. 重建复验

```bash
docker compose down
docker compose up -d --build
docker compose ps
```

确认四个容器恢复 `healthy`、三个 targets 仍为 `up`、Dashboard 自动加载，并再次执行一次 Agent 请求验证调用链路。`docker compose down` 不带 `-v` 时，`agent-data` 卷保留，重建后仍可通过 `GET /v1/runs/{旧run_id}` 查到历史运行。

## 模块 A 验收

在当前终端加载 `.env` 中的变量，供后续 `curl` 命令使用：

```bash
set -a
source .env
set +a
```

### 1. 健康检查

```bash
curl -i "http://127.0.0.1:${GATEWAY_PORT}/health/liveliness"
```

预期返回 HTTP 200。

### 2. 发起模型请求

```bash
curl -sS -w '\nHTTP %{http_code}\n' \
  "http://127.0.0.1:${GATEWAY_PORT}/v1/chat/completions" \
  -H "Authorization: Bearer ${LITELLM_MASTER_KEY}" \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "deepseek-flash",
    "messages": [
      {
        "role": "user",
        "content": "用一句话说明什么是幂等"
      }
    ],
    "max_tokens": 512
  }'
```

预期返回 HTTP 200，且 `choices[0].message.content` 非空。

### 3. 查询网关指标

```bash
curl -fsSL \
  -H "Authorization: Bearer ${LITELLM_MASTER_KEY}" \
  "http://127.0.0.1:${GATEWAY_PORT}/metrics/" \
  | grep '^litellm_' | head -20
```

预期看到真实的 `litellm_*` 指标。指标应在成功调用模型后查询。

### 4. 检查凭据隔离

只输出变量名和是否存在，不打印密钥值：

```bash
docker compose exec gateway python -c '
import os
for name in ("UPSTREAM_MODEL", "UPSTREAM_BASE_URL"):
    print(name, "=", os.getenv(name))
for name in ("UPSTREAM_API_KEY", "LITELLM_MASTER_KEY"):
    print(name, "SET =", bool(os.getenv(name)))
'
```

`UPSTREAM_API_KEY` 只注入 `gateway` 容器。后续 Agent 的 `GATEWAY_API_KEY` 和 Prometheus 的抓取 Token 使用同一个 `LITELLM_MASTER_KEY`，不传递上游厂商密钥。

## 已落实的安全与工程配置

- `litellm-config.yaml` 以只读方式挂载到容器内 `/app/config.yaml`。
- `UPSTREAM_API_KEY` 只注入 `gateway`；`agent` 只拿到 `${LITELLM_MASTER_KEY}` 作为 `GATEWAY_API_KEY`，Prometheus 只通过启动时生成、权限为 `600` 的 `/tmp/gateway-token` 读取同一网关凭据。
- 四个服务的宿主机端口全部绑定到 `127.0.0.1`，默认不对外网暴露。
- Prometheus 指标端点要求网关 Bearer Token。
- 上游厂商 API Key 与本地调用网关的凭证分离。
- `.env` 同时被版本控制和 Agent 镜像构建上下文排除；仓库和 Compose 配置中不硬编码真实密钥。
- Grafana 数据源和 Dashboard 均通过只读 provisioning 挂载，不依赖手工点击配置。

### 交付与凭据自检

| 检查项 | 结论 |
| --- | --- |
| Dockerfile 与依赖锁 | `agent/Dockerfile` 先复制 `package.json`、`package-lock.json` 执行 `npm ci`，再复制源码；`agent/package-lock.json` 已提交 |
| 构建上下文 | `agent/.dockerignore` 排除 `node_modules`、`data`、`.env`、`.env.*` 和日志；宿主机依赖不进入镜像 |
| 自建镜像 | `docker compose images` 显示 `chapter6-agent:latest` 为本目录 `./agent` 自建镜像，约 `444 MB` |
| Agent 容器凭据 | `agent` 仅注入 `GATEWAY_BASE_URL=http://gateway:4000` 和由 `LITELLM_MASTER_KEY` 映射的 `GATEWAY_API_KEY`，不存在 `UPSTREAM_API_KEY` |
| 密钥隔离 | `prometheus` 不直接保存静态密钥，启动时生成 `600` 权限 `/tmp/gateway-token`；`grafana`、`prometheus` 均无 `UPSTREAM_API_KEY` |
| 脱敏检查 | `README.md`、`check.md`、Compose 和配置文件中不含真实上游 Key、master key 或 Grafana 密码；未粘贴插值后的完整 Compose 配置 |
| 工程优化 | `agent/Dockerfile` 非 root 运行、依赖层缓存；`agent/.dockerignore` 瘦身构建上下文 |
| 重建复验 | 已执行 `docker compose down` 后 `docker compose up -d --build`，四服务恢复健康、targets UP、Dashboard 自动加载并重新验证 Agent 请求 |

## 本轮实际验收结果

以下为实际执行后的观察结果，密钥和完整 Compose 插值配置未写入文档：

- 四个容器均为 `healthy`：`gateway`、`agent`、`prometheus`、`grafana`。
- 四个宿主机探针均返回 HTTP 200：`/health/liveliness`、`/health`、`/-/healthy`、`/api/health`。
- Prometheus 三个抓取任务全部 `up`：`agent`、`gateway`、`prometheus`；`gateway` 使用 `/metrics/`。
- `gateway /metrics/` 未带凭据返回 HTTP 401，携带 Bearer Token 返回 HTTP 200，响应包含 137 行 `litellm_*` 指标。
- 真实 Agent 请求返回 `status=completed` 且 `output` 非空，例如验收截图中的运行 `run_61d8a8bc341844d5ba22504ae9556a9f`。
- 按验收截图记录，发送 Agent 请求前 `sum(litellm_proxy_total_requests_metric_total)` 为 `13`、`sum(agent_runs_total)` 为 `1`；请求并完成抓取后分别增长到 `14` 和 `2`（见 `screenshots/3-agent请求前.png` 与 `screenshots/3-2请求后promethus指标.png`）。
- Grafana Dashboard `Chapter 6 - Gateway & Agent` 自动加载，共 7 个面板；`screenshots/3-3grafana dashboard.png` 中 7 个面板均有真实非零数据：Gateway LLM 请求总数 `9`、Token 总量约 `14.9k`、Agent 运行总数 `2`、Agent 平均耗时约 `1.07 s`、Agent completed 状态 `2`、Gateway LLM 请求来源中 `curl/8.9.1` `3` 次 / Trae（`hertz`）`2` 次 / PI Agent `4` 次、Gateway 平均耗时约 `2.65 s`。
- 执行 `docker compose down` 后重新构建启动，四个服务恢复健康、三个 targets 仍为 `up`、Dashboard 自动加载；重建后的新请求 `run_46f9748e2ff04cdf8b47bfa3358b7bec` 返回 `completed` 且 `output` 非空，见 `screenshots/4-1重建与agent请求.png`。
- 重建后指标截图 `screenshots/4-2重建后指标.png` 显示，两侧计数在容器重启后随新 Agent 请求回升：网关代理请求计数由 `1` 升至 `2`，Agent 运行计数由 `1` 升至 `2`。此前复验中，重建前的历史运行也可通过 `GET /v1/runs/{run_id}` 读取，说明 `agent-data` 卷保留了运行记录。
- 凭据隔离检查：`agent` 中 `hasGatewayKey=true`、`hasUpstreamKey=false`；`prometheus`、`grafana` 中不存在 `UPSTREAM_API_KEY`。
- 工程优化检查：`agent` 容器运行用户为 `uid=1000(node)`，镜像构建依赖层命中缓存，Agent 镜像大小约 `444 MB`。
- 验收截图已补齐：见 `screenshots/` 目录及下方“验收截图”。

## 验收截图

以下截图均来自本轮真实运行：

- [入口健康检查](<screenshots/入口健康检查.png>)
- [网关与指标抓取](<screenshots/2-网关与指标抓取.png>)
- [3 请求前基线](<screenshots/3-agent请求前.png>)
- [3-1 Agent 执行与 run 结果](<screenshots/3-1agent执行与run结果.png>)
- [3-2 请求后 Prometheus 指标](<screenshots/3-2请求后promethus指标.png>)
- [3-3 Grafana Dashboard](<screenshots/3-3grafana dashboard.png>)
- [4-1 重建与 Agent 请求](<screenshots/4-1重建与agent请求.png>)
- [4-2 重建后指标](<screenshots/4-2重建后指标.png>)
