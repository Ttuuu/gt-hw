# 验收记录

## 验收范围与结论

- 模块 A：LiteLLM 网关，已验收。
- 模块 B：PI Agent，已验收。
- 模块 C：Prometheus 与 Grafana，已验收。
- 模块 D：Compose 四服务编排，已验收。
- 模块 E：可复现与重建复验，已验收；验收截图已补齐。

本文只记录实际观察到的结果。密钥、令牌和插值后的 Compose 配置未写入本文。

## 环境与版本

| 项目 | 当前值 |
| --- | --- |
| 验收日期 | 2026-12-23 |
| Compose 服务 | `gateway`、`agent`、`prometheus`、`grafana` |
| 网关镜像 | `ghcr.io/berriai/litellm:1.94.0` |
| Agent 基础镜像 | `node:24-bookworm-slim` |
| PI 依赖 | `@earendil-works/pi-agent-core@0.87.1`、`@earendil-works/pi-ai@0.87.1`、`prom-client@15.1.3` |
| Prometheus 镜像 | `prom/prometheus:v3.1.0` |
| Grafana 镜像 | `grafana/grafana:11.4.0` |
| 逻辑模型名 | `deepseek-flash` |

## 容器、端口与健康检查

`docker compose ps` 实际状态：

| 服务 | 状态 | 宿主机端口映射 |
| --- | --- | --- |
| `gateway` | `Up (healthy)` | `127.0.0.1:4000->4000/tcp` |
| `agent` | `Up (healthy)` | `127.0.0.1:8080->8080/tcp` |
| `prometheus` | `Up (healthy)` | `127.0.0.1:9090->9090/tcp` |
| `grafana` | `Up (healthy)` | `127.0.0.1:8765->8765/tcp` |

四个宿主机探针实际返回：

| 探针 | 结果 |
| --- | --- |
| `GET http://127.0.0.1:4000/health/liveliness` | HTTP 200，响应 `I'm alive!` |
| `GET http://127.0.0.1:8080/health` | HTTP 200，`{"status":"ok","service":"pi-agent","model":"deepseek-flash"}` |
| `GET http://127.0.0.1:9090/-/healthy` | HTTP 200 |
| `GET http://127.0.0.1:8765/api/health` | HTTP 200 |

## 模块 A：LiteLLM 网关

### 路由与指标

| 检查项 | 实际结果 |
| --- | --- |
| 逻辑模型路由 | 通过本地网关调用 `deepseek-flash` 返回非空回答；Agent 真实请求经网关成功返回 |
| 网关模型请求 | `Agent` 调用 `gateway:4000` 的 `/v1/chat/completions`，上游模型返回 HTTP 200 |
| `GET /metrics`（无尾斜杠） | 携带 Bearer Token 时返回 HTTP 307，重定向到 `/metrics/` |
| `GET /metrics/` 未带凭据 | HTTP 401 |
| `GET /metrics/` 携带 Bearer Token | HTTP 200，实际响应包含 137 行 `litellm_*` 指标 |
| 真实指标示例 | `litellm_proxy_total_requests_metric_total`、`litellm_requests_metric_total`、`litellm_total_tokens_metric_total`、`litellm_input_tokens_metric_total`、`litellm_output_tokens_metric_total`、`litellm_request_total_latency_metric_sum/count`、`litellm_spend_metric_total` |

### 配置检查

| 检查项 | 结论 |
| --- | --- |
| LiteLLM 配置只读挂载 | `./litellm-config.yaml:/app/config.yaml:ro` |
| Prometheus 导出已开启 | `litellm_settings.callbacks` 包含 `prometheus` |
| 指标端点鉴权 | `require_auth_for_metrics_endpoint: true` |
| 上游厂商 Key 注入范围 | 仅 `gateway` 容器的 `UPSTREAM_API_KEY` |
| 上游模型适配器 | `UPSTREAM_MODEL` 使用 `openai/` 前缀 |
| 真实 `.env` 排除 | `.env` 已列入 `.gitignore` 和 `.dockerignore` |

## 模块 B：PI Agent

### 接口与运行结果

| 检查项 | 实际结果 |
| --- | --- |
| `POST /v1/runs` 真实请求 | HTTP 200，返回 `run_id`、`status=completed`、非空 `output` |
| 运行示例 1 | `run_61d8a8bc341844d5ba22504ae9556a9f`，`status=completed`，输出：“幂等是指同一个操作执行一次和执行多次对系统状态产生的影响完全相同，即重复调用不会带来额外副作用。” |
| 运行示例 2 | `run_46f9748e2ff04cdf8b47bfa3358b7bec`，`status=completed`，输出非空，为重建后的链路复验请求 |
| `GET /v1/runs/{run_id}` | 返回同一条运行记录，包含 `tenant`、`input`、`output`、`status`、`duration_ms`、`model`、`usage` |
| 参数校验 | 缺少 `tenant` 返回 HTTP 400；不存在的 `run_id` 返回 HTTP 404 |
| 持久化文件 | 运行记录写入容器 `/app/data/runs/<run_id>.json`，对应命名卷 `agent-data` |

### Agent 指标

在 `tenant=demo` 的真实请求后，`GET /metrics` 实际输出：

```text
agent_runs_total{status="completed",tenant="demo"} 1
agent_run_duration_ms_sum{tenant="demo"} 608
agent_run_duration_ms_count{tenant="demo"} 1
```

验收截图 `screenshots/3-3grafana dashboard.png` 中 Grafana 面板显示的结果如下：

```text
Gateway LLM 请求总数: 9
Gateway Token 总量: 约 14.9k
Agent 运行总数: 2
Agent 平均耗时: 约 1.07 s
Agent 运行状态趋势: {"status":"completed"}=2
Gateway LLM 请求来源: {"user_agent":"curl/8.9.1"}=3, {"user_agent":"hertz"}=2, {"user_agent":"pi (linux 6.12.5-linuxkit; arm64)"}=4
Gateway 平均耗时: 约 2.65 s
```

其中 `hertz` 是 Trae 的客户端 User-Agent；Trae 直接调用 LiteLLM 网关，因此只增加 Gateway 侧指标，不增加 PI Agent 的 `agent_runs_total`。

### 凭据隔离

通过容器内变量存在性检查，不打印变量值：

```text
agent: user=node
agent: gatewayBaseUrl=http://gateway:4000
agent: hasGatewayKey=true
agent: hasUpstreamKey=false
prometheus: hasUpstreamKey=false
grafana: hasUpstreamKey=false
```

`prometheus` 容器内 `/tmp/gateway-token` 实际权限为 `-rw------- nobody nobody`，字节数为 51；`promtool check config /etc/prometheus/prometheus.yml` 返回 `SUCCESS`。

## 模块 C：Prometheus 与 Grafana

### Prometheus

`GET http://127.0.0.1:9090/api/v1/targets` 实际状态：

| Job | 抓取地址 | 状态 |
| --- | --- | --- |
| `agent` | `http://agent:8080/metrics` | `up` |
| `gateway` | `http://gateway:4000/metrics/` | `up` |
| `prometheus` | `http://localhost:9090/metrics` | `up` |

三个抓取任务均使用 15 秒间隔；网关抓取使用 `/metrics/` 和 `/tmp/gateway-token`；Prometheus 数据使用 `prometheus-data` 卷持久化到 `/prometheus`。

### Grafana

| 检查项 | 实际结果 |
| --- | --- |
| 页面/健康入口 | `http://127.0.0.1:8765/api/health` 返回 HTTP 200 |
| 数据源 provisioning | 自动加载 `Prometheus`，UID 为 `chapter6-prometheus`，地址 `http://prometheus:9090` |
| 数据源查询 | 通过 Grafana 数据源代理查询 Prometheus，7 个面板表达式均返回真实数据 |
| Dashboard provisioning | 自动加载 `chapter6-overview`，标题 `Chapter 6 - Gateway & Agent` |
| 面板数量 | 7 个面板，满足至少 4 个的要求 |
| 非零面板 | 7 个面板均有真实非零数据 |
| 外部客户端流量 | Trae 的 `POST /v1/chat/completions` 返回 200，`user_agent=hertz` 在 Gateway 请求来源面板中显示 2 次 |

面板实际查询值见上一节的 Grafana 查询结果。

## 模块 D：Compose 编排

- `docker-compose.yml` 定义 `gateway`、`agent`、`prometheus`、`grafana` 四个服务，并通过 Compose 项目网络互通。
- 四个服务均发布到宿主机 `127.0.0.1`，端口变量分别为 `GATEWAY_PORT`、`AGENT_PORT`、`PROMETHEUS_PORT`、`GRAFANA_PORT`。
- 四个服务均配置 healthcheck，依赖顺序实际生效：`gateway` healthy 后启动 `agent`，`agent` healthy 后启动 `prometheus`，`prometheus` healthy 后启动 `grafana`。
- `docker compose config --quiet` 校验通过，`docker compose config` 的插值结果未原样写入材料。
- `.env.example` 提供无密钥模板；`.env`、`node_modules`、Agent 运行数据被 `.gitignore` 排除；Agent 构建上下文通过 `agent/.dockerignore` 排除 `node_modules`、`data`、`.env` 和日志。
- `docker compose up -d --build` 一条命令启动全部服务；`docker compose down` 停止并移除容器，保留命名卷。

## 模块 E：可复现与重建复验

### 重建过程

实际执行：

```bash
docker compose down
docker compose up -d --build
```

重建后：

- `gateway`、`agent`、`prometheus`、`grafana` 四个容器均恢复 `healthy`。
- 四个宿主机探针均返回 HTTP 200。
- Prometheus 的 `agent`、`gateway`、`prometheus` 三个 target 均为 `up`。
- Grafana 自动加载 `chapter6-overview` Dashboard，未手工重新配置数据源。
- 重建前运行 `run_22f18bfafc02462c92cfa3c4ce8dcdb5` 通过 `GET /v1/runs/run_22f18bfafc02462c92cfa3c4ce8dcdb5` 仍可读取，状态为 `completed`。

### 重建后链路复验

在重建后等待抓取稳定，记录基线并发送新的 Agent 请求，截图 `screenshots/4-2重建后指标.png` 显示：

```text
clean baseline: gateway=1, agent=1
POST /v1/runs: run_46f9748e2ff04cdf8b47bfa3358b7bec, status=completed, output 非空
after scrape: gateway=2, agent=2
```

两条计数均高于基线，说明重建后的 `Agent -> LiteLLM -> 上游模型` 调用链和两侧指标采集均正常。

### 工程优化

| 优化项 | 位置 | 说明 |
| --- | --- | --- |
| 非 root 运行 | `agent/Dockerfile` 的 `USER node` | Agent 进程以 `uid=1000(node)` 运行，降低容器权限 |
| 依赖层缓存 | `agent/Dockerfile` 先复制依赖清单并 `npm ci`，再复制 `src` | 源码变化时依赖层可复用缓存 |
| 构建上下文瘦身 | `agent/.dockerignore` | 排除宿主机 `node_modules`、运行数据、`.env` 和日志 |

实际检查：`docker compose images` 中 `agent` 镜像约 `444 MB`，重复构建时依赖层显示 `CACHED`。

### 交付物与凭据检查

| 检查项 | 实际结果 |
| --- | --- |
| Dockerfile 与锁文件 | `agent/Dockerfile` 先复制 `package.json`、`package-lock.json` 执行 `npm ci`，再复制 `src`；`agent/package-lock.json` 存在 |
| 构建上下文 | `agent/.dockerignore` 排除 `node_modules`、`data`、`.env`、`.env.*` 和日志；宿主机 `node_modules` 不进入构建上下文 |
| 自建镜像 | `docker compose images` 显示 `chapter6-agent:latest` 为本目录自建镜像，约 `444 MB` |
| Agent 凭据配置 | `agent` 仅存在 `GATEWAY_API_KEY`（由 `LITELLM_MASTER_KEY` 映射），不存在 `UPSTREAM_API_KEY` |
| Prometheus 抓取凭据 | 容器启动时以 `umask 077` 写入 `/tmp/gateway-token`，实际权限 `-rw------- nobody nobody` |
| Grafana/其他服务隔离 | `prometheus`、`grafana` 中均不存在 `UPSTREAM_API_KEY` |
| 脱敏检查 | `README.md`、`check.md`、Compose 和配置文件中未写入真实 API Key、master key 或 Grafana 密码；未原样粘贴插值后的 Compose 配置 |

## 验收截图

以下截图保存在 `screenshots/` 目录，均来自本轮真实运行：

| 截图 | 对应验收内容 |
| --- | --- |
| [入口健康检查](<screenshots/入口健康检查.png>) | 四个宿主机入口健康检查 |
| [网关与指标抓取](<screenshots/2-网关与指标抓取.png>) | 网关请求、指标抓取和 Prometheus targets |
| [3 请求前基线](<screenshots/3-agent请求前.png>) | Agent 请求前指标基线 |
| [3-1 Agent 执行与 run 结果](<screenshots/3-1agent执行与run结果.png>) | Agent 运行结果和 `run_id` |
| [3-2 请求后 Prometheus 指标](<screenshots/3-2请求后promethus指标.png>) | 请求后两侧指标增长 |
| [3-3 Grafana Dashboard](<screenshots/3-3grafana dashboard.png>) | Dashboard 自动加载及多个面板真实非零数据 |
| [4-1 重建与 Agent 请求](<screenshots/4-1重建与agent请求.png>) | `docker compose down` 后重建并重新请求 |
| [4-2 重建后指标](<screenshots/4-2重建后指标.png>) | 重建后 Prometheus/Grafana 指标复验 |
