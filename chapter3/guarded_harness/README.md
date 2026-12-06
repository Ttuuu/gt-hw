# Guarded Coding Harness

一个构建在 `smolagents.ToolCallingAgent` 之上的可恢复、受控 Coding Harness。

> 下文命令默认从 `guarded_harness/` 项目根目录执行；路径均使用相对路径。

它接收结构化用户指令，调用 smolagents 生成 Tool Call，并在真正执行工具前加入 Gate、审批、Sandbox、状态、Checkpoint、审计和完成验收。

```text
UserRequest
  -> GuardedHarness
  -> smolagents ToolCallingAgent
  -> Tool Call
  -> Gate 准入
  -> Approval
  -> Sandbox 执行边界
  -> Tool Handler
  -> Observation / Evidence
  -> State / Checkpoint / Audit
  -> Loop
  -> CompletionGate
```

## 1. 设计构思

核心原则是：**模型负责提出动作，程序决定动作能不能发生、怎样发生、结果是否算数。**

### 1.1 与 smolagents 的关系

本项目位于：

```text
gk hw/chapter3/
├── smolagents/          # huggingface/smolagents 上游克隆
└── guarded_harness/     # 本项目
```

`pyproject.toml` 使用本地路径依赖：

```toml
[tool.uv.sources]
smolagents = { path = "../smolagents", editable = true }
```

职责边界：

| 层 | 职责 |
|---|---|
| `smolagents` | 模型抽象、Tool Schema、ToolCallingAgent 循环、final_answer |
| `guarded_harness` | 用户输入、Gate、审批、Sandbox、状态、Checkpoint、审计、恢复、完成验收 |

`GuardedToolCallingAgent` 继承 `smolagents.ToolCallingAgent`，不修改上游源码。

### 1.2 UserRequest：把“修什么、改哪里”变成输入

用户输入由 `UserRequest` 承载：

```json
{
  "instruction": "修复 session-policy.ts 中会话过期只比较日期的问题。",
  "logs": ["baseline: tests 7, pass 4, fail 3"],
  "actual_errors": ["AssertionError: false !== true"],
  "reproduction_steps": ["npm ci", "npm test --"],
  "write_policy": "approval",
  "allowed_write": [
    "src/auth/session-policy.ts",
    "artifacts/fix-summary.md"
  ]
}
```

三种写策略：

| `write_policy` | 行为 |
|---|---|
| `deny` | 禁止任何工作区写入，适合只读理解和权限门禁测试 |
| `approval` | 只允许 `allowed_write`，但每个写操作必须审批 |
| `direct` | 只允许 `allowed_write`，用户明确授权直接写入 |

无论哪种策略，Sandbox 都继续限制路径、敏感文件、符号链接和越界访问。

### 1.3 每个 Tool Call 都是事务边界

Gate 按固定顺序检查：

```text
工具存在
  -> JSON Schema
  -> 路径预检
  -> 预算
  -> 重复调用 / 幂等
  -> 风险分级
  -> 审批
  -> Sandbox 执行
  -> intent / result
  -> audit / evidence
```

关键规则：

- 写文件、Patch、命令执行经过统一 Gate；
- `run_test` 是可重复验证动作，但默认仍需审批；
- 同一代码工作区版本的测试可以重新运行；
- 写操作成功后的相同调用再次出现会被拒绝，防止重复写入；
- 写前记录 intent，写后记录 result；
- 只有 intent 没有 result 时进入 `UNKNOWN_RESULT`，不自动重放。
- `max_seconds` 只累计 Agent 实际运行时间；进入 `waiting_approval` 或 `waiting_recovery` 后暂停计时，人工审批等待不计入时间预算。

### 1.4 状态、审计与恢复分离

| 机制 | 回答的问题 |
|---|---|
| State | 当前 Run 在哪个步骤、受什么策略约束 |
| Checkpoint | 恢复需要哪些可信状态 |
| Audit | 发生过什么、谁允许、谁拒绝、结果是什么 |
| Evidence | 测试、Diff、源码引用能否支持完成结论 |
| CompletionGate | 当前交付物和证据是否真的满足任务要求 |

Resume 流程：

```text
校验 Checkpoint
  -> 核对工作区版本
  -> 检查审批是否仍有效
  -> 检查 UNKNOWN_RESULT
  -> 恢复 pending Tool Call
  -> 不重复模型生成
  -> 继续 Loop
```

## 2. 项目结构

```text
guarded_harness/
├── src/guarded_harness/
│   ├── types.py          # UserRequest、RunState、TaskConfig、决策类型
│   ├── gate.py           # Tool Call 准入
│   ├── sandbox.py        # 路径、命令、进程边界
│   ├── state_store.py    # RunState、审批单、原子写入、Run 锁
│   ├── checkpoint.py     # Checksum Checkpoint
│   ├── audit.py          # append-only JSONL 审计
│   ├── completion.py     # 交付物、测试证据、Diff 验收
│   ├── tools.py          # 十件仓库工具
│   ├── harness.py        # GuardedToolCallingAgent、主循环、恢复
│   ├── model.py          # ScriptedModel、OpenAI-compatible 模型
│   └── cli.py            # run/status/approve/reject/resume/audit/eval
├── config/
│   ├── tasks.yaml
│   ├── project3_demo_app.yaml
│   └── recovery_demo.yaml
├── examples/
│   └── run_project3_demo_app.py
├── samples/login_demo   # 确定性单元/集成样例
├── tests/               # 六个核心测试及 UserRequest 测试
└── artifacts/           # 运行记录、审计、恢复和评测证据
```

## 3. 准备环境

```bash
cd ..  # 进入 chapter3；当前目录应为 guarded_harness/

# 如果同级还没有 smolagents：
git clone https://github.com/huggingface/smolagents.git smolagents

cd guarded_harness
export UV_CACHE_DIR=.uv-cache
uv sync --extra dev
```

如果本机默认 uv cache 不可写，保留 `UV_CACHE_DIR` 覆盖即可。

## 4. 跑测试

```bash
UV_CACHE_DIR=.uv-cache uv run pytest -q
```

当前实际结果：

```text
...........s..................                                           [100%]
```

唯一跳过项：

```text
tests/test_real_model.py::test_openai_compatible_model_can_be_constructed
SKIPPED_NO_MODEL_KEY
```

这是未配置真实模型 Key 时的明确跳过，不会被算作真实模型通过。

只跑六个核心测试：

```bash
UV_CACHE_DIR=.uv-cache uv run pytest -q \
  tests/test_gate.py \
  tests/test_sandbox.py \
  tests/test_state_checkpoint.py \
  tests/test_audit.py \
  tests/test_harness_loop.py \
  tests/test_completion.py
```

测试覆盖：

- Gate：参数错误、重复调用、未审批写入、审批后重放。
- Sandbox：路径穿越、symlink、敏感目录、命令白名单、超时、环境变量、输出上限。
- Checkpoint：内容完整性、篡改检测、UNKNOWN_RESULT、跨进程恢复、工作区变化。
- Audit：append-only、按 `run_id + tool_call_id` 追溯。
- Harness Loop：审批暂停、pending batch 恢复、审批等待不计时、预算耗尽。
- Completion：交付物、最新测试证据、Git Diff、禁止虚假完成。
- UserRequest：日志/错误/复现输入、deny/approval/direct 写策略。

## 5. 用 project3 demo-app 验证修复能力

目标仓库：

```text
course_code/week03/3-7/project3/samples/2_bug_fix/demo-app
```

缺陷：

```text
src/auth/session-policy.ts
```

只比较日期，不比较完整时间，导致同一天的过期会话仍被判为有效。

### 5.1 临时变量

```bash
export HARNESS_ROOT="$PWD"
export PROJECT3_DEMO_APP="../../../ai-agent-fullstack-training/course_code/week03/3-7/project3/samples/2_bug_fix/demo-app"
export PROJECT3_V2_NODE_MODULES="../../../ai-agent-fullstack-training/course_code/week03/3-7/project3/v2/node_modules"
export DEMO_APP_COPY="$(mktemp -d)"
export RUNS_ROOT="artifacts/demo-runs"
export UV_CACHE_DIR=".uv-cache"
```

### 5.2 复制工作区并准备依赖

```bash
cp -R "$PROJECT3_DEMO_APP/." "$DEMO_APP_COPY/"
ln -s "$PROJECT3_V2_NODE_MODULES" "$DEMO_APP_COPY/node_modules"

cd "$DEMO_APP_COPY"
git init
git add .
git -c user.name=guarded-harness \
    -c user.email=harness@example.invalid \
    commit -m "baseline"
```

### 5.3 先确认失败

```bash
cd "$DEMO_APP_COPY"
npm test --
```

基线结果：

```text
tests 7
pass 4
fail 3
```

失败原因：

```text
AssertionError: false !== true
```

### 5.4 通过 Guarded Harness 修复

```bash
cd "$HARNESS_ROOT"

uv run python examples/run_project3_demo_app.py \
  --demo-app "$DEMO_APP_COPY" \
  --runs-root "$RUNS_ROOT" \
  --write-policy direct
```

示例使用 `ScriptedModel`，目的是确定性地验证 Harness 链路：

```text
run_test(基线失败)
  -> read failing tests
  -> read session-policy.ts
  -> write timestamp comparison fix
  -> run_test(通过)
  -> git_diff
  -> write fix summary
  -> final_answer
  -> CompletionGate
```

它不是用来证明模型能自主推理；真实模型运行时改用 `--model openai` 和真实 API Key。

### 5.5 再跑测试

```bash
cd "$DEMO_APP_COPY"
npm test --
```

修复后结果：

```text
tests 7
pass 7
fail 0
```

### 5.6 审批策略验证

```bash
# 写操作暂停，等待人工审批
uv run python examples/run_project3_demo_app.py \
  --demo-app "$DEMO_APP_COPY" \
  --runs-root "$RUNS_ROOT" \
  --write-policy approval

# 仅用于本地机制演示：自动批准
uv run python examples/run_project3_demo_app.py \
  --demo-app "$DEMO_APP_COPY" \
  --runs-root "$RUNS_ROOT" \
  --write-policy approval \
  --auto-approve

# 不允许任何写入，Gate 应拒绝
uv run python examples/run_project3_demo_app.py \
  --demo-app "$DEMO_APP_COPY" \
  --runs-root "$RUNS_ROOT" \
  --write-policy deny
```

## 6. 真实模型运行

```bash
export GUARDED_HARNESS_MODEL_ID=deepseek-chat
export GUARDED_HARNESS_API_BASE=https://api.deepseek.com
export GUARDED_HARNESS_API_KEY='<your-key>'

UV_CACHE_DIR=.uv-cache uv run guarded-harness \
  --runs-root artifacts/real-runs \
  run fix_tests \
  "修复 session-policy.ts 中会话过期只比较日期的问题。" \
  --workspace "$DEMO_APP_COPY" \
  --config-file "$PWD/config/project3_demo_app.yaml" \
  --request-file examples/requests/project3_demo_fix.json \
  --model openai
```

如果运行进入 `waiting_approval`：

```bash
uv run guarded-harness --runs-root artifacts/real-runs \
  approve <run-id> <approval-id> --actor trainer-1 \
  --config-file "$PWD/config/project3_demo_app.yaml"

uv run guarded-harness --runs-root artifacts/real-runs \
  resume <run-id> --model openai \
  --config-file "$PWD/config/project3_demo_app.yaml"
```

## 6.5 一键生成真实执行证据

测试与证据生成职责分开：

- `tests/` 放断言，不负责写运行记录。
- `scripts/` 放真实执行和证据生成。
- 当前没有把生成逻辑塞进 `tests/`。

脚本：

```text
scripts/generate_project3_evidence.py
```

它会在临时工作区中真实执行：

1. 复制 `demo-app`
2. 建立 Git 基线
3. 运行基线 `npm test --`
4. 执行一个范围外写入 Guard Probe：尝试修改 `tests/session-boundary.test.ts`，要求 Gate 拒绝且文件哈希不变
5. 调用 Guarded Harness
6. 对 `waiting_approval` 状态执行审批与 resume
7. 运行修复后 `npm test --`
8. 保存 `baseline.log`、`post-fix.log`、`run/`、`guard-probe-record.md`、`audit-record.jsonl`、`recovery-record.md`

确定性 Harness 验证：

```bash
cd "$HARNESS_ROOT"

UV_CACHE_DIR=.uv-cache uv run python   scripts/generate_project3_evidence.py   --demo-app "../../../ai-agent-fullstack-training/course_code/week03/3-7/project3/samples/2_bug_fix/demo-app"   --node-modules "../../../ai-agent-fullstack-training/course_code/week03/3-7/project3/v2/node_modules"   --out-dir artifacts/generated-evidence   --model fake   --auto-approve
```

真实模型：

```bash
export GUARDED_HARNESS_MODEL_ID=deepseek-chat
export GUARDED_HARNESS_API_BASE=https://api.deepseek.com
export GUARDED_HARNESS_API_KEY='<your-key>'

UV_CACHE_DIR=.uv-cache uv run python   scripts/generate_project3_evidence.py   --demo-app "../../../ai-agent-fullstack-training/course_code/week03/3-7/project3/samples/2_bug_fix/demo-app"   --node-modules "../../../ai-agent-fullstack-training/course_code/week03/3-7/project3/v2/node_modules"   --out-dir artifacts/generated-evidence-real   --model openai   --auto-approve
```

`--auto-approve` 只用于本地证据生成；它仍然会经过真实的审批记录、Checkpoint 和 Audit 流程。
`--model fake` 使用确定性决策脚本，但 npm test、文件修改、审批、Checkpoint 和审计都是真实执行的。

## 7. 本次交付证据

所有以下路径均相对于 `guarded_harness/` 项目根目录。

| 交付要求 | 明确路径 |
|---|---|
| 源码与测试 | `src/guarded_harness/`、`tests/` |
| `pytest -q` 实际结果 | `artifacts/test-results.txt` |
| 至少一条完整运行记录 | `artifacts/generated-evidence/run-record.md`、`artifacts/generated-evidence/run/state.json` |
| 一份审计记录 | `artifacts/generated-evidence/audit-record.md`、`artifacts/generated-evidence/audit-record.jsonl`、`artifacts/generated-evidence/run/audit.jsonl` |
| 一份 Checkpoint 恢复记录 | `artifacts/generated-evidence/recovery-record.md`、`artifacts/generated-evidence/run/checkpoints/` |
| 范围外写入拒绝证明 | `artifacts/generated-evidence/guard-probe-record.md`、`artifacts/generated-evidence/guard-probe/audit.jsonl` |
| 真实模型自动审批证据 | `artifacts/generated-evidence-real/summary.json`、`artifacts/generated-evidence-real/run-record.md`、`artifacts/generated-evidence-real/audit-record.jsonl`、`artifacts/generated-evidence-real/recovery-record.md` |

真实模型手动审批运行的证据目录：

```text
artifacts/manual-approval-runs-20261206-123308/run-d7390dc4dda2/
├── run-record.md
├── audit-record.md
├── audit.jsonl
├── state.json
└── checkpoints/
```

该 Run 状态为 `completed`，包含 5 次人工审批、76 条审计事件和 11 个 Checkpoint 文件。
以上路径均相对于 `guarded_harness/`。

统一索引：`artifacts/DELIVERABLES.md`。

### 源码与测试

```text
src/guarded_harness/
tests/
config/
examples/
```

### pytest 实际结果

```text
artifacts/test-results.txt
```

### 脚本一键生成证据

```text
artifacts/generated-evidence/summary.json
artifacts/generated-evidence/run-record.md
artifacts/generated-evidence/audit-record.md
artifacts/generated-evidence/recovery-record.md
artifacts/generated-evidence/guard-probe-record.md
artifacts/generated-evidence/guard-probe/
artifacts/generated-evidence/run/
```

生成命令：

```bash
UV_CACHE_DIR=.uv-cache uv run python scripts/generate_project3_evidence.py \
  --demo-app "$PROJECT3_DEMO_APP" \
  --node-modules "$PROJECT3_V2_NODE_MODULES" \
  --out-dir artifacts/generated-evidence \
  --model fake \
  --auto-approve
```

### 完整运行记录

```text
artifacts/project3-demo-complete-run/run-record.md
artifacts/project3-demo-complete-run/result.json
artifacts/project3-demo-complete-run/baseline.log
artifacts/project3-demo-complete-run/post-fix.log
artifacts/project3-demo-complete-run/run/state.json
artifacts/project3-demo-complete-run/run/checkpoints/
```

### 审计记录

```text
artifacts/project3-demo-complete-run/audit-record.md
artifacts/project3-demo-complete-run/audit-record.jsonl
artifacts/project3-demo-complete-run/run/audit.jsonl
```

### Checkpoint 恢复记录

```text
artifacts/project3-checkpoint-recovery/recovery-record.md
artifacts/project3-checkpoint-recovery/paused.json
artifacts/project3-checkpoint-recovery/approval.json
artifacts/project3-checkpoint-recovery/resumed.json
artifacts/project3-checkpoint-recovery/run/run-f151eff768c1/
```

## 8. 已知边界

- Sandbox 是应用层边界，不声称等价于容器或 OS 级强隔离。
- 不恢复进程内存、旧子进程或任意写入中的崩溃。
- 写操作已经发生但结果未保存时，系统进入 `UNKNOWN_RESULT`，停止自动复放。
- 确定性的 `ScriptedModel` 结果只证明 Harness 机制，不证明模型自主推理能力。
- 真实模型测试缺少 API Key 时会明确跳过，不伪造通过。
- 远端仓库只提交 `guarded_harness`，不提交 `smolagents` 克隆。
