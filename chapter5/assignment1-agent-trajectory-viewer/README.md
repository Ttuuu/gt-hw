# 作业五：Agent 对话调用轨迹 Viewer

![轨迹总览](screenshots/trace-overview.png)

这是一个面向 **Codex Agent 一次完整对话**的调用轨迹可视化项目。它将 Codex session JSONL 转换为统一轨迹模型，并以 Turn 泳道、调用瀑布图、汇总指标和详情抽屉展示模型调用、Shell、文件变更等执行过程。

页面中的示例不是手工构造的演示数据：受控 Codex 会话真实执行了“阅读代码 → 运行测试 → 修复代码 → 回归测试”，原始事件流、归一化轨迹、运行摘要和截图均已随项目保留。

## 1. 作业理解

作业要求实现一个 Agent 对话轨迹可视化页面或工具，并展示：

- 一次完整对话的总运行时长；
- 对话轮次；
- 每次调用的开始时间；
- 每次调用的持续时长；
- 每次调用的内容或内容摘要；
- 加分项：调用类型、状态、父子关系、错误信息、模型/工具名称；
- 图形形式可读且能正确反映调用先后关系；
- 项目可运行，并提供真实示例数据或演示截图。

本项目使用 Codex 作为 Agent Harness，并额外实现一个**外部可观测性层**。Viewer 不替代 Codex 的 Agent Loop、上下文装配或工具执行，只负责读取 Codex 产生的事件并还原执行时间线。

## 2. 作业要求与实现对应

| 作业要求 | 本项目实现 |
|---|---|
| 总运行时长 | 使用首个 Turn 开始到最后一个 Turn 结束的墙钟时间 |
| 对话轮次 | 按 `turn_id` 聚合为 Turn 泳道 |
| 调用开始时间 | 使用 Codex 事件中的毫秒时间戳 |
| 调用持续时间 | 使用事件起止时间；Shell 另外兼容 `duration` 字段 |
| 调用内容/摘要 | 展示 Reasoning、AgentMessage、命令、文件变更、MCP、Plan 等 |
| 调用类型和状态 | 类型着色，完成/失败状态与错误退出码高亮 |
| 父子调用 | Turn 为根节点；同轮模型调用与后续工具调用建立逻辑父子关系 |
| 模型/工具名称 | 展示模型标识、工具名和调用 ID |
| 可运行说明 | 本文提供安装、采集、解析、启动和测试命令 |
| 真实示例 | `artifacts/raw/`、`frontend/public/data/sample-trace.json` 和 `screenshots/` |

## 3. 整体架构

```text
codex exec --json
        │
        ├── stdout JSONL（辅助执行流）
        └── ~/.codex/sessions/**/rollout-*.jsonl
                         │
                         ▼
                scripts/capture_sample.sh
              裁剪非必要上下文并脱敏
                         │
                         ▼
                 codex-trace parse
                         │
                         ▼
              normalized trace JSON
                         │
                         ▼
           Vue 3 SPA：汇总 / 瀑布图 / 详情
```

核心边界：

- **Codex**：负责模型调用、工具调度、沙箱和 Agent Loop。
- **Python 解析器**：只做事件标准化、脱敏、时间计算和结构校验。
- **Vue Viewer**：只消费统一 JSON，不直接读取 Codex 私有状态。
- **原始证据**：保留脱敏后的 Codex 持久化事件流和 `exec --json` 标准输出流。

## 4. 页面说明

### 总览页

![轨迹总览](screenshots/trace-overview.png)

- 顶部四个指标：总运行时长、对话轮次、调用总数、失败调用数。
- 支持按调用类型、状态和关键词筛选。
- Turn 泳道按时间顺序排列。
- 每条调用条的位置和宽度对应真实开始时间及持续时长。

### 调用详情

![失败调用详情](screenshots/trace-call-detail.png)

点击调用条或调用行后展示：

- 调用类型、状态、开始时间、结束时间和持续时长；
- 模型、工具和父调用；
- 内容摘要；
- 完整命令、输出、错误或文件变更详情。

## 5. 项目结构

```text
assignment1-agent-trajectory-viewer/
├── README.md
├── pyproject.toml
├── src/codex_trace/             # JSONL 解析、脱敏、校验和 CLI
├── tests/                       # Python 单元测试
├── samples/demo-app/            # 真实采集会话使用的失败样例工程
├── scripts/capture_sample.sh    # 受控 Codex 会话采集脚本
├── frontend/                    # Vue 3 + TypeScript + Vite SPA
├── artifacts/
│   ├── raw/                     # 脱敏原始会话事件
│   └── run/                     # 真实运行摘要
├── screenshots/                 # 内置浏览器生成的真实截图
├── requirements/                # 作业需求记录
├── plans/                       # 工作包与开发任务
├── design/                      # 技术栈、架构、接口与前端设计
└── check/                       # 需求追踪、测试和验收证据
```

## 6. 环境要求

- Python 3.12+
- `uv`
- Node.js 20+ 和 npm
- 已安装并完成登录的 `codex` CLI（仅重新采集真实会话时需要）

## 7. 安装与启动

在项目根目录执行：

```bash
uv sync --dev
cd frontend
npm install
npm run dev
```

打开：

```text
http://127.0.0.1:4173/
```

默认读取：

```text
frontend/public/data/sample-trace.json
```

如果运行环境无法访问默认 `uv` 缓存目录，可以使用项目内缓存：

```bash
UV_CACHE_DIR="$PWD/.uv-cache" uv sync --dev
```

## 8. 重新采集真实 Codex 会话

采集脚本会：

1. 将 `samples/demo-app` 复制到临时目录；
2. 调用当前已登录的 `codex exec --json`；
3. 根据 `thread_id` 找到 Codex 持久化 session；
4. 只保留轨迹所需事件，并脱敏家目录与临时路径；
5. 生成归一化 JSON；
6. 执行 schema 校验；
7. 写入运行摘要。

执行：

```bash
./scripts/capture_sample.sh
```

产物：

| 产物 | 路径 |
|---|---|
| 脱敏持久化 session | `artifacts/raw/sample-session.jsonl` |
| `exec --json` 输出流 | `artifacts/raw/sample-exec-stream.jsonl` |
| stderr | `artifacts/raw/sample-session.stderr.log` |
| 运行摘要 | `artifacts/run/summary.json` |
| Viewer 数据 | `frontend/public/data/sample-trace.json` |

脚本不读取 `.env`，不复制 API Key。若 Codex 未登录或网络不可用，脚本会保留真实错误并退出，不会生成伪造数据。

## 9. 解析已有 Codex Session

```bash
uv run codex-trace parse \
  "$HOME/.codex/sessions/YYYY/MM/DD/rollout-example.jsonl" \
  --out frontend/public/data/sample-trace.json \
  --home "$HOME"

uv run codex-trace validate frontend/public/data/sample-trace.json
```

CLI：

```text
codex-trace parse <session.jsonl> --out <trace.json> [--home <path>]
codex-trace validate <trace.json>
```

解析器兼容：

- `session_meta`；
- `task_started` / `task_complete`；
- `thread_settings_applied`；
- `item_completed` 中的 Reasoning、AgentMessage、CommandExecution、FileChange、MCP、Plan 和子 Agent；
- 缺失时间字段、未知事件和损坏 JSONL 的诊断记录。

## 10. 测试

Python：

```bash
uv run pytest -q
```

前端单元测试：

```bash
cd frontend
npm test
```

类型检查与生产构建：

```bash
cd frontend
npm run build
```

当前结果见：

```text
check/06-test-report.md
```

一键验证：

```bash
./scripts/verify.sh
```

## 11. 交付证据

| 作业交付项 | 明确路径 |
|---|---|
| 源码 | `src/codex_trace/`、`frontend/src/` |
| 测试 | `tests/`、`frontend/tests/` |
| `pytest -q` 实际结果 | `check/06-test-report.md` |
| 至少一条完整真实运行记录 | `artifacts/run/summary.json`、`artifacts/raw/sample-session.jsonl` |
| 归一化轨迹数据 | `frontend/public/data/sample-trace.json` |
| 页面总览截图 | `screenshots/trace-overview.png` |
| 调用详情截图 | `screenshots/trace-call-detail.png` |
| 需求、设计、测试和验收 | `requirements/`、`plans/`、`design/`、`check/` |

## 12. 设计取舍与限制

- 原生日志可能包含开发者指令、技能配置和本机环境信息，因此交付的“原始 JSONL”是**只保留轨迹相关事件的脱敏事件流**，不是完整用户目录快照。
- 当前时间线以 Codex 的持久化 session 为主数据源；`exec --json` 标准输出流用于交叉验证和故障诊断。
- 非常短的工具调用可能记录为 `0 ms`，这是上游毫秒级事件精度导致，不伪造最小耗时。
- 当前定位是本地分析工具，不包含账号系统、数据库和远程上传；轨迹 JSON 可直接在构建产物中被替换。
- 本项目不是 Codex 插件，也不会修改 Codex、DSH 或 Pi 的源码。
