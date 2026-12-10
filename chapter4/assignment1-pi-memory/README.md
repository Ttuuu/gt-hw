# 作业一：基于 pi 的项目级长期记忆

## 作业要求的三张截图

Feishu 作业页对第一题的要求原文是：

> 提交可运行代码和三张截图：建库结果、查询对比与回答、更新后的回答。

下面三张截图与这句话逐项对应。截图由使用者在本机终端真实执行 CLI 后截取，不是从运行日志重新渲染的图片。

> 截图中的 `ExperimentalWarning: SQLite is an experimental feature` 是 Node.js 内置 SQLite 的运行时提示，不是工具失败。判断结果以 `OK`、`MEMORY_NOT_FOUND` 和测试退出码为准。

### 截图一：建库结果

`memory_remember` 经过契约、权限、Tool Runtime 和审计后，把概念真实写入 OKF bundle，并返回实际保存路径。截图中的关键输出是：

```text
OK · OK
已更新概念 concepts/tests/session-test-entry
记忆类别：验证事实
落盘：.../concepts/tests/session-test-entry.md
```

截图中没有 `APPROVAL_REQUIRED`，说明普通记忆写入/更新不触发逐条人工审批。

![建库结果](screenshots/微信图片_2026-12-10_210115_224.png)

### 截图二：查询对比与回答

关闭当前进程后启动新的 CLI 进程，调用 `memory_recall` 从项目长期记忆中查询同一个概念，并与当前测试文件核对。截图包含：

```text
来源：用户原始提问（...）；仓库文件（...）；工具输出（...）
检查时间：...
文件快照：tests/test_session.py=sha256:...
```

这证明查询结果不是当前会话里的临时变量，也证明回答能够追溯用户原话、仓库定位和测试输出。

![查询对比与回答](screenshots/微信图片_2026-12-10_210120_284.png)

### 截图三：更新后的回答

把测试从 `tests/test_session.py` 迁移到 `tests/auth/test_session.py`，运行新测试，再更新同一个概念 ID。截图同时出现：

```text
Ran 2 tests ... OK
已更新概念 concepts/tests/session-test-entry
```

这证明项目变化后旧记录会被更新，回答和文件快照不再停留在旧测试入口。

![更新后的回答](screenshots/微信图片_2026-12-10_210126_118.png)

删除也是第一题要求支持的第四个动作，但不占用作业指定的三张截图。删除的 `APPROVAL_REQUIRED`、人工批准、执行成功和删除后 `MEMORY_NOT_FOUND` 记录保存在 `artifacts/assignment1/run.log` 与 `artifacts/assignment1/audit.log` 中。

## 0. 交付结论

本目录交付的是一套**项目级、跨 Run、可审计、可复核**的长期记忆，而不是把整段对话塞进向量库，也不是另写一个 Agent Loop。

记忆以 OKF（Open Knowledge Format v0.2）的 Markdown 概念落盘；Agent 在每次 Run 开工前只看到概念目录摘要，需要细节时再通过 `memory_recall` 读取全文。记忆写入和更新属于低风险持久化，经过权限检查、Tool Runtime 和审计后直接执行；删除不可逆，默认进入人工审批。

本 README 先展示作业要求的三张真实 CLI 截图，再按以下结构展开：

1. 作业要求与实现对应关系；
2. 真实使用场景和边界；
3. 架构设计与数据模型；
4. 实现文件和测试；
5. 实际运行结果；
6. 产物说明。

## 1. 作业要求与本实现的对应关系

| 作业要求 | 本实现 | 可复核证据 |
| --- | --- | --- |
| 项目级长期记忆，而不是会话级记忆 | 用工作区真实路径生成稳定 `project_id`，记忆存放在独立 OKF bundle 中 | `src/memory.ts` 的 `projectIdForRoot`；`summary.json` 的项目 ID |
| 新进程、下一次任务仍能读回 | 记忆不依赖进程内变量；新 Node 进程打开同一工作区即可读取同一 bundle | 截图二；`tests/unit/kg_memory.test.ts` 的跨会话回读测试 |
| 记忆要能区分要求、事实、推断和待确认信息 | `category` 使用 `requirement`、`fact`、`inference`、`unconfirmed` | `src/memory.ts`、`src/contract.ts`、`tests/unit/kg_memory.test.ts` |
| 保存时要记录来源、时间、适用范围和代码现场 | `sources`、`checkedAt`、`scope`、`codeVersion`、`fileHashes` | 概念 frontmatter；`memory_recall` 输出 |
| 来源不能只写“用户说的”或“模型判断的” | 结构化区分 `user`、`repository`、`tool_output`、`external`、`model` | `sources` schema；来源校验测试 |
| Agent 先看目录，需要时再取全文 | 系统提示词注入标题、ID、描述；全文由 `memory_recall(id)` 按需读取 | `src/pi/prompt-client.ts`；提示词测试 |
| 普通记忆写入不应逐条人工确认 | `write_requires_confirmation: false`，但仍需要 `memory:write` 权限并写审计 | `config/platform.yaml`；截图一 |
| 项目变化后要更新旧记录 | 用同一概念 ID 更新正文、来源和文件快照，旧测试入口不再返回 | 截图三；`tests/unit/kg_memory.test.ts` |
| 删除等不可逆操作需要审批 | `delete_requires_confirmation: true`，审批绑定工具名、参数摘要和 Trace | `run.log` 与 `audit.log` 中的 `APPROVAL_REQUIRED`、审批和删除执行记录 |
| 证据要能复核，而不是只写结论 | 同时提供自动运行记录、审计日志、记忆目录清单和作业要求的三张真实终端截图 | `artifacts/`、`screenshots/` |

本作业的实现重点是“记忆生命周期”和“执行边界”，不是证明某个模型每次都能正确选择记忆工具。模型是否选对工具属于 Agent 行为；工具是否被允许、写入什么、是否留痕，则属于 Harness 和 Tool Runtime 的职责。

## 2. 场景分析

### 2.1 场景一：新任务复用登录项目知识

使用者打开同一个登录示例仓库，希望 Agent 不必每次重新通读：

```text
tests/auth/test_session.py
python -m unittest tests.auth.test_session -v
```

第一次任务把“测试入口”和“运行命令”写入项目记忆。下一次 Run 的提示词只出现概念标题和 ID；Agent 判断需要细节时再调用 `memory_recall id=concepts/tests/session-test-entry`。

这类内容适合记为 `fact`，因为测试命令和文件快照都可以重新验证。

### 2.2 场景二：测试迁移后更新同一概念

项目把测试从：

```text
tests/test_session.py
```

迁移到：

```text
tests/auth/test_session.py
```

继续保留旧概念会让下一次 Run 使用过期入口。因此实现要求用同一个概念 ID 更新，而不是新增一个看似相关的旧概念。更新后的 `fileHashes` 和 `tool_output` 必须指向新代码现场和本次测试结果。

这对应作业中的“记忆会变化”：记忆不是一次性写入的静态文档，而是需要随着代码版本和验证结果更新。

### 2.3 场景三：删除过期概念

删除会改变项目知识库，而且不能从当前概念文件直接恢复，属于高风险动作。因此：

- 写入/更新：权限检查后执行，记录审计；
- 删除：先创建 `APPROVAL_REQUIRED` 审批单，人工批准后再执行；
- 删除后：当前概念不可读，但 `log.md` 保留 `Deletion` 历史，审计保留完整 Trace。

### 2.4 哪些内容不应该写入

本实现不把下列内容自动当作长期事实：

- 模型没有验证的猜测；
- 用户顺口提到但尚未确认的部署信息；
- 一次性调试细节；
- 密钥、令牌、`.env` 内容和敏感配置；
- 当前工作区之外的文件内容。

模型可以组织记忆正文，但正文中的依据必须能追溯到结构化来源。`model` 来源只能支持 `inference`，不能单独支撑 `fact`。

## 3. 架构设计

### 3.1 分层关系

本工程基于课程 `project4/v2` 的 pi Codebase Agent 扩展，不复制 Agent 主循环：

```text
用户任务
  │
  ▼
pi Coding Agent Loop
  │  选择工具、读取结果、继续下一步
  ▼
Tool Registry + Contract
  │  工具是否存在、参数是否合法、字段语义是否正确
  ▼
Policy Engine / Tool Runtime
  │  权限、沙箱、风险分级、审批、预算、审计
  ▼
memory_remember / memory_recall / memory_delete
  │
  ▼
OkfMemory
  │
  ▼
memory/okf/projects/<project-id>/
  ├── index.md
  ├── log.md
  └── concepts/**.md
```

各层职责：

| 层次 | 作用 |
| --- | --- |
| `@earendil-works/pi-agent-core` / `pi-coding-agent` | 模型循环和工具调用协议 |
| 课程 `project4/v2` Tool Runtime | 工具注册、参数契约、权限、沙箱、审批、审计和预算 |
| 本作业新增的 OKF Memory | 项目记忆的读写、索引、日志、来源和生命周期 |

记忆不是另一个隐藏 Agent，也不是每次请求都重建的向量索引。它是一个由 Agent 显式调用的工具层。

### 3.2 项目身份

项目 ID 不依赖随机 session ID，而是由工作区真实路径决定：

```text
slug(workspace basename) + "-" + sha256(realpath(workspace))[:12]
```

例如样例工作区对应：

```text
login-demo-32b75a9200bb
```

设计含义：

- 同一工作区的新进程、新会话命中同一份记忆；
- 不同工作区即使共享记忆根目录，也不能互相读取；
- 工作区移动到另一个真实路径会被视为新项目，避免复制出来的仓库错误共享“当前测试入口”一类事实。

### 3.3 记忆目录

```text
memory/okf/projects/<project-id>/
  index.md                 # 按 type 分组的目录，供渐进披露
  log.md                   # Creation / Update / Deletion 历史
  concepts/
    tests/
      session-test-entry.md
```

概念文件是 YAML frontmatter + Markdown 正文：

```yaml
type: TestEntry
category: fact
title: 登录会话测试入口
checked_at: "2026-12-10T12:52:31.584Z"
scope: login_demo 样本工作区
file_hashes:
  - tests/test_session.py=sha256:...
sources:
  - kind: user
    ref: conversation:user-turn-1
    quote: 记住登录会话测试入口
  - kind: repository
    ref: README.md:15
  - kind: tool_output
    ref: command:python -m unittest tests.test_session -v
    quote: Ran 2 tests ... OK
```

写入和读取都会拒绝绝对路径、`..` 和 OKF 保留文件名，防止跳出项目记忆目录。

### 3.4 一次记忆操作的数据流

普通写入：

```text
Agent
  └─ memory_remember
       ├─ Contract：type/category/sources/checkedAt 校验
       ├─ Policy：memory:write 权限
       ├─ Runtime：记录审计
       └─ OkfMemory：写概念、同步 index.md 和 log.md
```

删除：

```text
Agent
  └─ memory_delete
       ├─ Contract + Policy
       ├─ Runtime：创建审批单，返回 APPROVAL_REQUIRED
       ├─ 人工：approvals decide / approvals execute
       └─ OkfMemory：删除概念、同步 index.md、追加 Deletion
```

## 4. 记忆数据模型

### 4.1 认识论类别

`category` 回答“这条知识有多确定、下次能怎样使用”，它和 OKF 的 `type` 不是一回事。

| category | 例子 | 使用方式 |
| --- | --- | --- |
| `requirement` | 维护者规定不能通过延长会话有效期绕过边界 | 在适用范围内作为约束，但修改仍要经过执行检查 |
| `fact` | 某条测试命令在指定代码版本运行成功 | 作为有条件事实，环境或代码变化后重新验证 |
| `inference` | 模型猜测缓存层可能影响退出登录 | 用于安排检查，不能当作已确认原因 |
| `unconfirmed` | 旧文档提到部署由 Supervisor 管理，尚未核对现网 | 暂不据此执行部署或不可逆操作 |

### 4.2 来源类别

一条记忆可以同时有多个来源：

| kind | 含义 | ref 示例 | quote |
| --- | --- | --- | --- |
| `user` | 用户原始提问或指令 | `conversation:user-turn-3` | 用户原话 |
| `repository` | 仓库代码、测试或文档 | `README.md:15` | 可选 |
| `tool_output` | 命令、测试、Trace 或工具结果 | `command:pytest` | 关键输出 |
| `external` | 网页、外部文档或服务 | URL、文档 ID | 可选 |
| `model` | 模型自己的推断 | `agent:step-8` | 推断原话 |

关键约束：

- 记忆正文由模型组织，但来源不能混写；
- `user` 只表示用户真实说过的内容，不表示“模型替用户总结了一句”；
- `model` 不能单独支撑 `fact`；
- `fact` 至少需要一条 `repository`、`tool_output` 或 `external` 来源；
- CLI 不能自动读取聊天记录，真实 Agent 运行时必须把当轮用户原话写入 `user.quote`；系统能留下审计，但不能代替人工核对原话真实性。

### 4.3 事实快照

写入 `fact` 时，`codeVersion` 和 `fileHashes` 至少提供一个。证据脚本为 README 和测试文件计算 SHA-256，记录的是“这条事实是在哪个代码现场验证的”，而不是文件创建时间。

当前样例的 `fileHashes` 形如：

```text
tests/test_session.py=sha256:75bfad...
```

## 5. 源码、配置与测试

```text
src/memory.ts                         OKF 概念读写、项目 ID、索引、日志、删除
src/tools/memory.ts                    remember / recall / delete 三件工具
src/pi/prompt-client.ts               开跑前注入记忆摘要
src/platform.ts                       装配 OkfMemory 与记忆工具
src/contract.ts                       记忆 ID、类别、时间、来源与事实快照契约
config/platform.yaml                  记忆开关、bundle、写入/删除审批配置
config/prompts.yaml                   模型使用长期记忆的规则
tests/unit/kg_memory.test.ts          长期记忆核心测试
scripts/assignment1/run.mjs           确定性真实验收脚本
screenshots/                          使用者真实终端截图
```

测试覆盖：

- OKF frontmatter、`index.md`、`log.md` 同步；
- 按 ID 读取、关键词检索、跨进程回读；
- 路径穿越、空 type、空 sources 拒绝；
- 写入/更新不审批、删除要求审批；
- `fact` 必须有代码版本或文件哈希，且必须有可验证来源；
- 来源类别和用户原话展示；
- 不同项目隔离；
- 删除后不可读取，索引与日志同步。

## 6. 运行与验收

要求：

- Node.js `>= 22.19.0`
- Python 3
- `jq`（手工构造 CLI 参数时需要）

在项目根目录执行：

```bash
cd "gk hw/chapter4/assignment1-pi-memory"
npm install
npm run check
npm test
npm run evidence
```

说明：

- `npm test` 中的 HITL 用例需要监听 `127.0.0.1`，受限沙箱可能返回 `EPERM`，应在普通本机终端执行；
- `npm run evidence` 不需要模型密钥，它调用 CLI 的 `invoke` 入口，绕过模型但不绕过 Tool Runtime；
- `npm run evidence` 会重建隔离工作副本和证据账本，真实执行写入、回读、更新、审批删除和审计；
- 该命令只生成文本证据；截图由使用者实际运行 CLI 后另行保存。

最近一次真实执行结果：

```text
npm run check
# 通过，无 TypeScript 类型错误

npm test
# Test Files  15 passed (15)
# Tests       131 passed (131)

npm run evidence
# 成功
# Python unittest: Ran 2 tests ... OK
# 删除探针后 memory_recall: MEMORY_NOT_FOUND
# source_provenance_recorded: true
```

## 7. 产物说明

| 产物 | 路径 | 证明内容 |
| --- | --- | --- |
| 完整运行记录 | `artifacts/assignment1/run.log` | 写入、跨进程回读、测试、更新、审批删除的完整命令和输出 |
| 审计记录 | `artifacts/assignment1/audit.log` | 工具执行、策略决定、审批和成功/失败事件 |
| 汇总 | `artifacts/assignment1/summary.json` | 项目 ID、审批单、测试入口和验收开关 |
| 记忆目录清单 | `artifacts/assignment1/memory-tree.txt` | 本次项目记忆实际落盘文件 |
| 证据工作副本 | `artifacts/assignment1/workspace/login_demo` | 本轮验收使用的隔离样例仓库 |
| 证据账本 | `artifacts/assignment1/runtime.db` | 本轮证据运行独占的 SQLite 审计与审批库 |
| 作业三张截图 | `screenshots/` | 建库结果、查询对比与回答、更新后的回答 |

`summary.json` 的关键检查全部为 `true`：

```json
{
  "write_returned_path": true,
  "write_without_approval": true,
  "new_process_read": true,
  "update_visible": true,
  "delete_requires_approval": true,
  "delete_enforced": true,
  "test_exit_code": 0,
  "source_provenance_recorded": true
}
```

## 8. 复现方式

自动证据（推荐用于 CI 和复核）：

```bash
npm run evidence
```

该命令重建隔离工作副本，执行：

1. 写入项目记忆；
2. 启动新进程回读；
3. 迁移测试并运行；
4. 更新同一概念；
5. 写入删除探针；
6. 发起删除审批并执行；
7. 验证删除结果并保存审计。

手工 CLI 证据（截图的来源）：

```bash
cd "gk hw/chapter4/assignment1-pi-memory"
rm -rf .manual-demo
mkdir -p .manual-demo
cp -R samples/1_login_demo .manual-demo/login_demo
export DEMO_DIR="$PWD/.manual-demo/login_demo"

(cd "$DEMO_DIR" && python -m unittest tests.test_session -v)
```

随后按照 `memory_remember → memory_recall → 迁移测试并更新 → memory_delete → approvals decide/execute → memory_recall + audit` 的顺序执行；完整的 JSON 参数和命令可以沿用证据脚本 `scripts/assignment1/run.mjs` 中的同一组字段。

`.manual-demo/` 已被 `.gitignore` 忽略，不会污染工作区。

## 9. 设计边界与取舍

- **不是向量数据库方案**：OKF 的目录、ID、类别、来源和 Markdown 正文本身就是可审查的检索结构；本作业重点是治理和生命周期，而不是相似度检索效果。
- **不是每写一条记忆都审批**：普通记忆写入和更新是低风险、可审计的持久化；删除等不可逆动作才进入人工门禁。
- **不是让模型自由决定事实**：正文可以由模型组织，但 `sources` 和 `category` 必须分开记录，`fact` 必须有可验证来源和代码现场。
- **不是承诺模型永远选对工具**：本作业验证 Tool Runtime、OKF 生命周期、审批和审计是否可靠；模型行为仍需单独评估。
- **不是工作区写操作**：记忆写入落在独立 OKF bundle，不修改登录示例仓库；需要修改仓库时才走仓库工具的沙箱和审批路径。
- **不是聊天记录自动抓取器**：CLI 无法自动读取聊天上下文，真实运行时必须由模型把当轮用户原话写入 `user.quote`，并由审计保存证据。
