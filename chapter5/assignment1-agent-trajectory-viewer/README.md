# 作业五：Codex Agent 对话调用轨迹 Viewer

本项目读取 Codex Desktop/CLI 持久化的会话 JSONL，把一次真实 Agent 对话转换为统一的 Turn / Call 轨迹模型，并通过 Vue 3 页面展示：

- 总运行时长、对话轮次、调用总数和失败数；
- 每个 Turn 中模型回复、推理、Shell、文件变更等调用的先后顺序；
- 每次调用的开始时间、持续时长、状态、摘要和详情；
- 模型、工具、父调用、错误退出码和输出内容。

示例数据来自一次真实的 Codex 两轮会话，不是手工构造的数据。

## 1. 依赖与运行

### 环境要求

- Python 3.12+
- [uv](https://docs.astral.sh/uv/)
- Node.js 20+
- npm
- Codex Desktop 或 Codex CLI，并且本机已经产生过会话文件

Viewer 不读取 `.env`，不需要配置模型 API Key。它只读取 Codex 已经写入本机的 session JSONL。

### 安装依赖

在项目根目录执行：

```bash
uv sync --dev

cd frontend
npm ci
cd ..
```

如果默认的 uv 缓存目录不可写，可以使用项目内缓存：

```bash
UV_CACHE_DIR="$PWD/.uv-cache" uv sync --dev
```

### 拉取最新 Codex 对话

先正常结束一次 Codex 对话，然后执行：

```bash
./scripts/pull_latest_session.sh
```

脚本默认从 `$CODEX_HOME/sessions` 中选择最近修改的 `.jsonl` 文件。也可以显式指定某个会话：

```bash
./scripts/pull_latest_session.sh \
  "$HOME/.codex/sessions/2026/12/12/rollout-example.jsonl"
```

脚本会依次完成：

1. 读取最新 Codex session；
2. 只保留轨迹展示所需的事件；
3. 脱敏家目录、临时路径和常见密钥；
4. 写入脱敏后的原始事件：`artifacts/raw/sample-session.jsonl`；
5. 生成 Viewer 数据：`frontend/public/data/sample-trace.json`；
6. 执行轨迹 schema 校验；
7. 更新运行摘要：`artifacts/run/summary.json`。

### 启动页面

```bash
cd frontend
npm run dev
```

打开：

```text
http://127.0.0.1:4173/
```

如果页面已经打开，重新执行 `pull_latest_session.sh` 后刷新页面，即可显示最新会话。

当前实现是**会话快照刷新**，不是逐 token 实时流。通常在一次 Codex Turn 结束后拉取，页面展示的是已经落盘的真实事件。

## 2. 示例数据与演示入口

### 页面入口

```text
http://127.0.0.1:4173/
```

默认加载：

```text
frontend/public/data/sample-trace.json
```

### 当前示例

| 项目 | 值 |
|---|---|
| Session ID | `01a269e5-8b9b-7260-b420-72c9037c7feb` |
| 模型 | `newapi-2/deepseek-v4.1-flash` |
| 对话轮次 | 2 |
| 调用总数 | 28 |
| 模型调用 | 11 |
| 工具调用 | 15 |
| 失败调用 | 0 |
| 会话时长 | 2 分 45 秒 |

两轮用户输入分别是：

1. 查看 chapter5 内容并总结 5.1-5.4；
2. 询问 Agent 评测是否有可观测工具。

示例文件：

| 类型 | 路径 |
|---|---|
| 脱敏原始事件 | `artifacts/raw/sample-session.jsonl` |
| 运行摘要 | `artifacts/run/summary.json` |
| 归一化轨迹 | `frontend/public/data/sample-trace.json` |
| 数据格式说明 | `design/04-api-design.md` |

### 数据安全检查

提交前已对以下文件进行扫描：

- `artifacts/raw/sample-session.jsonl`
- `artifacts/run/summary.json`
- `frontend/public/data/sample-trace.json`

以下模式命中数均为 0：

- 本机绝对家目录路径；
- `sk-...` 形式密钥；
- `Authorization: Bearer ...`；
- `api_key`、`access_token`、`password` 等赋值型凭据；
- `/private/var/folders/...` 私有临时路径。

示例中的家目录统一替换为 `~`，临时目录统一替换为 `$TMPDIR`，常见密钥字段替换为 `[REDACTED]`。

## 3. 运行截图

### 调用轨迹总览

![调用轨迹总览](screenshots/trace-live-overview.png)

页面顶部为运行指标，中部为筛选器，底部按 Turn 展示调用瀑布图。条形位置对应开始时间，条形宽度对应持续时长。

### 调用详情

![调用详情](screenshots/trace-live-detail.png)

点击任意调用可查看类型、状态、起止时间、持续时长、模型、工具、父调用、摘要以及完整命令和输出。

## 4. 轨迹图包含的信息

| 信息 | 展示方式 |
|---|---|
| 总运行时长 | 首个 Turn 开始至最后一个 Turn 结束的墙钟时间 |
| 对话轮次 | 每个用户请求聚合为一个 Turn 泳道 |
| 调用类型 | 模型推理、模型回答、Shell、文件变更、MCP、子 Agent、计划 |
| 开始时间 | UTC 时间轴位置与详情中的毫秒时间 |
| 持续时长 | 瀑布图宽度、行尾数值和详情 |
| 调用状态 | `completed`、`error`，失败调用高亮 |
| 调用摘要 | 模型文本、命令、文件路径或工具名称 |
| 调用详情 | 完整消息、命令输出、错误和文件变更 JSON |
| 父子关系 | 同轮模型调用与后续工具调用的逻辑父子关联 |
| 模型与工具 | Session 模型、调用工具名和调用 ID |
| 解析诊断 | 损坏 JSONL、未知事件和截断详情数量 |

## 5. 设计思路与实现方式

### 总体结构

```text
Codex Desktop / CLI
        │
        ▼
$CODEX_HOME/sessions/**/rollout-*.jsonl
        │
        ▼
scripts/pull_latest_session.sh
  ├── 选择最新会话
  ├── 裁剪轨迹事件
  ├── 家目录 / 临时路径 / 密钥脱敏
  └── 生成脱敏原始事件
        │
        ▼
codex-trace parse
        │
        ▼
统一 Trace JSON
        │
        ▼
Vue 3 Viewer
  ├── 汇总卡片
  ├── 类型 / 状态 / 关键词筛选
  ├── Turn 泳道与调用瀑布图
  └── 调用详情抽屉
```

### Python 数据层

- `src/codex_trace/parser.py`
  - 解析 `session_meta`、`task_started/task_complete`、`thread_settings_applied` 和 `item_completed`；
  - 把原始事件映射为 Turn 和 Call；
  - 兼容事件时间、`duration` 字段和逻辑父子关系；
  - 对缺失字段、未知事件和损坏 JSONL 记录诊断信息。
- `src/codex_trace/redaction.py`
  - 替换家目录、临时目录、Bearer Token、API Key、密码等敏感文本。
- `src/codex_trace/cli.py`
  - 提供 `parse` 与 `validate` 子命令；
  - 使用临时文件加 `os.replace` 原子写入轨迹 JSON。

### Vue 展示层

- Vue 3 + TypeScript + Vite + Element Plus；
- `buildTimelineRows` 负责时间比例、持续宽度和父子缩进；
- `TraceCall` 统一承载模型、工具、状态、时间、摘要和详情；
- 支持类型、状态、关键词筛选及 Turn 折叠；
- 空数据、字段缺失和加载失败均有明确状态。

### 安全边界

- Viewer 不改 Codex、DSH 或 Pi 的源码；
- 不读取用户 `.env`，不管理或复制模型 API Key；
- 只消费脱敏后的本地 session 快照；
- 脱敏 raw JSONL 与归一化 JSON 都可独立审计；
- 页面不渲染未转义 HTML。

## 6. 项目结构

```text
assignment1-agent-trajectory-viewer/
├── README.md
├── pyproject.toml
├── src/codex_trace/                 # 解析、脱敏、校验和 CLI
├── tests/                           # Python 单元测试
├── scripts/
│   ├── pull_latest_session.sh       # 拉取并生成最新 Codex 轨迹
│   ├── capture_sample.sh            # 可选：启动受控示例会话
│   └── verify.sh                    # 一键验证
├── frontend/
│   ├── src/                         # Vue 3 页面和组件
│   ├── tests/                       # Vitest 测试
│   └── public/data/sample-trace.json
├── artifacts/
│   ├── raw/sample-session.jsonl
│   └── run/summary.json
├── screenshots/
│   ├── trace-live-overview.png
│   └── trace-live-detail.png
├── requirements/
├── plans/
├── design/
└── check/
```

## 7. 测试与验证

Python：

```bash
uv run pytest -q
```

前端：

```bash
cd frontend
npm test
npm run build
```

一键验证：

```bash
./scripts/verify.sh
```

实际测试结果与覆盖率记录见：

```text
check/06-test-report.md
```

## 8. 交付证据

| 交付项 | 路径 |
|---|---|
| 源码 | `src/codex_trace/`、`frontend/src/` |
| 测试 | `tests/`、`frontend/tests/` |
| 拉取最新会话脚本 | `scripts/pull_latest_session.sh` |
| 完整示例会话 | `artifacts/raw/sample-session.jsonl` |
| 运行摘要 | `artifacts/run/summary.json` |
| 归一化轨迹 | `frontend/public/data/sample-trace.json` |
| 运行总览截图 | `screenshots/trace-live-overview.png` |
| 调用详情截图 | `screenshots/trace-live-detail.png` |
| 测试报告 | `check/06-test-report.md` |
| 验收总结 | `check/07-acceptance.md` |

## 9. 已知限制

- 页面读取的是会话快照，需要执行拉取脚本后刷新，不是逐 token 实时推送；
- 非常短的工具调用可能只有 `0 ms`，这是上游事件精度导致；
- 默认选择最近修改的 session；如果同时存在多个会话，建议显式传入 JSONL 路径；
- 当前定位是本地分析工具，不包含账号、数据库、远程上传或多人协作功能。
