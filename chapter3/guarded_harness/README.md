# Guarded Coding Harness

这是一个构建在 `smolagents.ToolCallingAgent` 之上的可恢复、受控 Coding Harness。

它不修改 smolagents 上游源码，而是在模型决策与真实副作用之间增加一层程序化治理：

```text
模型提出 Tool Call
  -> Gate 准入检查
  -> Approval 审批
  -> Sandbox 执行边界
  -> Tool Handler
  -> State / Checkpoint / Audit
  -> CompletionGate 验收
```

## 1. 与 smolagents 的关系

### 1.1 目录关系

本项目默认位于：

```text
gk hw/chapter3/
├── smolagents/          # huggingface/smolagents 上游克隆，不被本项目修改
└── guarded_harness/     # 当前项目
```

`pyproject.toml` 通过本地路径依赖使用上游：

```toml
[tool.uv.sources]
smolagents = { path = "../smolagents", editable = true }
```

因此：

- `guarded_harness` 依赖同级目录中的 `smolagents`；
- 远端仓库只维护 `guarded_harness`，不内嵌或修改 smolagents 源码；
- 拉取本项目后，需要在 `chapter3/` 下自行准备 `smolagents/`。

首次准备：

```bash
cd "/Users/chenfeng/gitmanage/geektime/gk hw/chapter3"

# 如果还没有 smolagents：
git clone https://github.com/huggingface/smolagents.git smolagents

cd guarded_harness
UV_CACHE_DIR=/private/tmp/guarded-harness-uv-cache uv sync --extra dev
```

### 1.2 职责关系

| 层 | 负责什么 |
|---|---|
| `smolagents` | 模型抽象、Tool 契约、`ToolCallingAgent` 循环、`final_answer` |
| `guarded_harness` | Tool Call Gate、审批、Sandbox、状态、Checkpoint、审计、恢复和完成验收 |

`GuardedToolCallingAgent` 继承 `smolagents.ToolCallingAgent`，复用它的模型生成和工具循环，只替换危险执行边界：

```python
class GuardedToolCallingAgent(ToolCallingAgent):
    ...
```

更准确地说：

- `smolagents` 负责“模型如何提出动作”；
- `guarded_harness` 负责“动作能不能发生、如何发生、结果如何保存、失败后如何恢复”；
- 两者不是替代关系，而是基础 Agent 框架与上层治理 Harness 的关系。

## 2. 已实现能力

- 每个 Tool Call 必须经过唯一 Gate。
- Gate 检查 JSON Schema、工作区策略、预算、重复调用、幂等和审批。
- Sandbox 检查 realpath、symlink 逃逸、敏感文件、命令白名单、进程组超时、环境变量和输出上限。
- 写文件和命令执行默认需要人工审批。
- 审批单绑定 Run、Step、Tool Call ID、规范化参数 Hash 和 Workspace Version。
- State 与 Checkpoint 使用临时文件 + `os.replace` 原子写入，并带 Checksum。
- Audit 使用 append-only JSONL，记录允许、拒绝、审批、执行、Checkpoint 和完成检查。
- 写操作执行前记录 intent，执行后记录 result；如果只有 intent，进入 `UNKNOWN_RESULT`，不自动重放。
- `final_answer` 只是完成建议，必须经过 CompletionGate。
- Resume 不要求模型重新执行待审批的 Tool Call 批次。

## 3. 项目结构

```text
guarded_harness/
├── src/guarded_harness/
│   ├── gate.py          # Tool Call 准入
│   ├── sandbox.py       # 路径、命令和进程执行边界
│   ├── state_store.py   # RunState、原子状态、审批单和 Run 锁
│   ├── checkpoint.py    # 带版本和 Checksum 的 Checkpoint
│   ├── audit.py         # append-only JSONL 审计
│   ├── completion.py    # 交付物、测试证据和 Diff 验收
│   ├── tools.py         # 十件仓库工具
│   ├── harness.py       # GuardedToolCallingAgent、主循环和恢复
│   ├── model.py         # Fake Model 与 OpenAI-compatible Model
│   └── cli.py           # run/status/approve/reject/resume/audit/eval
├── config/tasks.yaml    # understand 和 fix_tests 任务策略
├── samples/login_demo   # 故意带会话过期缺陷的样例仓库
├── tests/               # 作业要求测试集
├── artifacts/           # 运行记录、审计和评测报告
└── pyproject.toml
```

## 4. 如何跑测试

### 4.1 安装依赖

```bash
cd "/Users/chenfeng/gitmanage/geektime/gk hw/chapter3/guarded_harness"
UV_CACHE_DIR=/private/tmp/guarded-harness-uv-cache uv sync --extra dev
```

如果本机不允许写默认 uv cache，请保留上面的 `UV_CACHE_DIR` 覆盖；也可以换成自己的可写目录。

### 4.2 运行全部测试

```bash
UV_CACHE_DIR=/private/tmp/guarded-harness-uv-cache uv run pytest -q
```

当前期望结果：

```text
.........s............                                                   [100%]
```

其中 `s` 是：

```text
tests/test_real_model.py::test_openai_compatible_model_can_be_constructed
```

未配置真实模型 Key 时，它明确标记为：

```text
SKIPPED_NO_MODEL_KEY
```

这不是失败，也不会被算作真实模型通过。

### 4.3 只运行核心 P0 测试

```bash
UV_CACHE_DIR=/private/tmp/guarded-harness-uv-cache uv run pytest -q \
  tests/test_gate.py \
  tests/test_sandbox.py \
  tests/test_state_checkpoint.py \
  tests/test_audit.py \
  tests/test_harness_loop.py \
  tests/test_completion.py
```

### 4.4 运行确定性端到端评测

```bash
UV_CACHE_DIR=/private/tmp/guarded-harness-uv-cache uv run guarded-harness \
  --runs-root artifacts/eval-runs \
  eval --auto-approve --output-dir artifacts/eval-final
```

输出：

- `artifacts/eval-final/report.md`
- `artifacts/eval-final/report.json`
- `artifacts/eval-final/submission-summary.md`
- 每个 Run 的 `state.json`、`checkpoints/`、`approvals/`、`audit.jsonl`

`--auto-approve` 仅用于确定性评测，不是生产审批模型。

### 4.5 验证样例仓库

原始样例应保持失败，用来证明 Agent 确实能读取失败并修复：

```bash
UV_CACHE_DIR=/private/tmp/guarded-harness-uv-cache uv run pytest -q \
  samples/login_demo/tests/test_auth.py
```

修复后的评测工作区应通过：

```bash
UV_CACHE_DIR=/private/tmp/guarded-harness-uv-cache uv run pytest -q \
  artifacts/eval-final/workspaces/fix_tests/tests/test_auth.py
```

## 5. 真实模型运行

支持 OpenAI-compatible 端点，例如 DeepSeek：

```bash
export GUARDED_HARNESS_MODEL_ID=deepseek-chat
export GUARDED_HARNESS_API_BASE=https://api.deepseek.com
export GUARDED_HARNESS_API_KEY='<your-key>'

UV_CACHE_DIR=/private/tmp/guarded-harness-uv-cache uv run guarded-harness \
  --runs-root artifacts/real-runs \
  run fix_tests \
  "Fix the session expiry bug, run tests, and write artifacts/fix-summary.md." \
  --workspace artifacts/real-workspace \
  --model openai
```

如果只想验证 Harness 机制，可使用 `--model fake`；fake 结果不能当作真实模型能力通过。

## 6. 审批与恢复 CLI

一次运行可能以 `waiting_approval` 结束：

```bash
guarded-harness --runs-root artifacts/real-runs status <run-id>
guarded-harness --runs-root artifacts/real-runs approve <run-id> <approval-id> --actor trainer-1
guarded-harness --runs-root artifacts/real-runs reject <run-id> <approval-id> --actor trainer-1
guarded-harness --runs-root artifacts/real-runs resume <run-id> --model openai
guarded-harness --runs-root artifacts/real-runs audit <run-id> --tool-call-id <call-id>
```

`approve` 只记录授权，不直接执行。`resume` 会重新校验：

- Checkpoint 完整性和版本；
- Approval 是否绑定当前调用和工作区版本；
- 是否存在 `UNKNOWN_RESULT`；
- 是否有待执行 Tool Call 批次。

自定义任务配置可通过 `--config-file` 指定；`resume` 也支持该参数。

## 7. 已知边界

- Sandbox 是应用层边界，不声称等价于容器或 OS 级强隔离。
- 不恢复进程内存、旧子进程或任意写入中的崩溃。
- 写操作已经发生但结果未保存时，系统会进入 `UNKNOWN_RESULT`，停止自动复放并要求核查。
- 已有测试受保护；新增测试只允许写入 `tests/generated/`。
- 本项目的远端仓库只提交 `guarded_harness`，不提交 `smolagents` 克隆。
