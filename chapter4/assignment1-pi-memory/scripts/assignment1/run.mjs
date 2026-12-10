import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import {
  appendFileSync,
  cpSync,
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  realpathSync,
  renameSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { homedir } from "node:os";
import { basename, dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { parse as parseYaml, stringify as stringifyYaml } from "yaml";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const artifacts = join(root, "artifacts", "assignment1");
const workspace = join(artifacts, "workspace", "login_demo");
const evidenceConfigDir = join(artifacts, "config");
const evidenceConfigPath = join(evidenceConfigDir, "platform.yaml");
const logPath = join(artifacts, "run.log");
const auditPath = join(artifacts, "audit.log");
const memoryTreePath = join(artifacts, "memory-tree.txt");
const summaryPath = join(artifacts, "summary.json");

rmSync(artifacts, { recursive: true, force: true });
mkdirSync(dirname(workspace), { recursive: true });
cpSync(join(root, "samples", "1_login_demo"), workspace, { recursive: true });
mkdirSync(artifacts, { recursive: true });

// 证据运行使用独立的 SQLite 账本，避免上一次运行或手工实验混进本次 audit.log。
cpSync(join(root, "config"), evidenceConfigDir, { recursive: true });
const evidenceConfig = parseYaml(readFileSync(evidenceConfigPath, "utf8"));
evidenceConfig.runtime.database = "../runtime.db";
evidenceConfig.memory.bundle = "../../../memory/okf";
evidenceConfig.prompt.file = "prompts.yaml";
evidenceConfig.tasks.file = "tasks.yaml";
evidenceConfig.sandbox.root = "../workspace/login_demo";
writeFileSync(evidenceConfigPath, stringifyYaml(evidenceConfig), "utf8");

// 同一工作区重复执行时先清掉本项目的 OKF bundle，保证第一次写入稳定显示“已记住”，
// 而不是被上一次运行留下的同 ID 概念改写成“已更新”。
const expectedProjectId = projectIdForRoot(realpathSync(workspace));
const expectedProjectMemory = join(root, "memory", "okf", "projects", expectedProjectId);
rmSync(expectedProjectMemory, { recursive: true, force: true });

writeFileSync(logPath, "");

/**
 * 产物里只保留相对路径。运行目录和 Node 解释器属于本机现场信息，
 * 对复核作业没有帮助，也不应进入提交记录。
 */
function portable(text) {
  return String(text)
    .replaceAll(process.execPath, "node")
    .replaceAll(root, ".")
    .replaceAll(homedir(), "~")
    .replace(
      /\(node:\d+\) ExperimentalWarning: SQLite is an experimental feature and might change at any time\n\(Use `node --trace-warnings \.\.\.` to show where the warning was created\)\n?/g,
      "",
    );
}

function log(message) {
  const line = portable(message);
  process.stdout.write(`${line}\n`);
  appendFileSync(logPath, `${line}\n`, "utf8");
}

function run(command, args, options = {}) {
  const result = spawnSync(command, args, {
    cwd: options.cwd ?? root,
    encoding: "utf8",
    env: {
      ...process.env,
      NO_COLOR: "1",
      HITL_MODE: "disabled",
    },
  });
  const output = `${result.stdout ?? ""}${result.stderr ?? ""}`.trimEnd();
  log(`$ ${command} ${args.join(" ")}`);
  if (output) log(output);
  if (result.status !== 0 && !options.allowFailure) {
    throw new Error(`命令失败，退出码 ${result.status}`);
  }
  return { status: result.status, output };
}

function cli(args, options = {}) {
  return run(
    process.execPath,
    ["--import", "tsx", "src/cli.ts", "--config", evidenceConfigPath, "--dir", workspace, ...args],
    { cwd: root, ...options },
  );
}

function approvalId(output) {
  const matched = output.match(/approval=([0-9a-f-]{36})/i);
  if (!matched) throw new Error("工具输出里没有 approval id");
  return matched[1];
}

function decideAndExecute(id) {
  cli([
    "approvals",
    "decide",
    id,
    "--decision",
    "approve",
    "--actor",
    "trainer-1",
    "--roles",
    "maintainer",
  ]);
  return cli(["approvals", "execute", id]);
}

function remember(args) {
  const executed = cli(["invoke", "memory_remember", JSON.stringify(args)]);
  if (executed.output.includes("APPROVAL_REQUIRED")) {
    throw new Error("memory_remember 不应要求人工审批；只有高风险删除才应进入审批");
  }
  if (!/\bOK\b/.test(executed.output)) throw new Error("memory_remember 没有执行成功");
  return { output: executed.output };
}

const oldTest = join(workspace, "tests", "test_session.py");
const oldCommand = "python -m unittest tests.test_session -v";
const newTest = join(workspace, "tests", "auth", "test_session.py");
const newCommand = "python -m unittest tests.auth.test_session -v";

if (!existsSync(oldTest)) throw new Error(`缺少初始测试入口 ${oldTest}`);

log("# 1. 写入项目长期记忆");
const initial = remember({
  id: "concepts/tests/session-test-entry",
  type: "TestEntry",
  category: "fact",
  title: "登录会话测试入口",
  description: "登录会话测试文件、运行命令与来源",
  tags: ["auth", "session", "test"],
  checkedAt: new Date().toISOString(),
  scope: "login_demo 样本工作区",
  fileHashes: [fileHash("README.md"), fileHash("tests/test_session.py")],
  body:
    "# 当前测试入口\n\n" +
    "- 测试文件：`tests/test_session.py`\n" +
    `- 运行命令：\`${oldCommand}\`\n` +
    "- 来源：`README.md` 与会话测试文件。",
  sources: [
    {
      kind: "user",
      ref: "conversation:assignment1-provenance-request",
      quote: "还有记忆来源呀。是模型生成的还是用户原始提问（或者还有其他来源？）",
    },
    { kind: "repository", ref: "README.md:15" },
    { kind: "repository", ref: "tests/test_session.py:1" },
  ],
});

log("# 2. 独立新进程回读并核对文件");
const firstRecall = cli([
  "invoke",
  "memory_recall",
  '{"id":"concepts/tests/session-test-entry"}',
]);
if (!firstRecall.output.includes("tests/test_session.py")) {
  throw new Error("新进程没有读回旧测试入口");
}
if (!firstRecall.output.includes("用户原始提问")) {
  throw new Error("新进程没有读回用户原始指令来源");
}
if (!existsSync(oldTest)) throw new Error("旧测试文件不存在");
log(`文件存在性校验：${oldTest}`);

log("# 3. 迁移项目测试并更新长期记忆");
mkdirSync(dirname(newTest), { recursive: true });
writeFileSync(join(workspace, "tests", "auth", "__init__.py"), "", "utf8");
renameSync(oldTest, newTest);
const readmePath = join(workspace, "README.md");
const updatedReadme = readFileSync(readmePath, "utf8")
  .replaceAll("tests/test_session.py", "tests/auth/test_session.py")
  .replaceAll("tests.test_session", "tests.auth.test_session");
writeFileSync(readmePath, updatedReadme, "utf8");
run("python", ["-m", "unittest", "tests.auth.test_session", "-v"], { cwd: workspace });

const updated = remember({
  id: "concepts/tests/session-test-entry",
  type: "TestEntry",
  category: "fact",
  title: "登录会话测试入口",
  description: "登录会话测试文件、运行命令与来源",
  tags: ["auth", "session", "test"],
  checkedAt: new Date().toISOString(),
  scope: "login_demo 样本工作区",
  fileHashes: [fileHash("README.md"), fileHash("tests/auth/test_session.py")],
  body:
    "# 当前测试入口\n\n" +
    "- 测试文件：`tests/auth/test_session.py`\n" +
    `- 运行命令：\`${newCommand}\`\n` +
    "- 迁移记录：测试已从 `tests/test_session.py` 移至 `tests/auth/test_session.py`。",
  sources: [
    {
      kind: "user",
      ref: "conversation:assignment1-provenance-request",
      quote: "还有记忆来源呀。是模型生成的还是用户原始提问（或者还有其他来源？）",
    },
    { kind: "repository", ref: "README.md:15" },
    { kind: "repository", ref: "tests/auth/test_session.py:1" },
    {
      kind: "tool_output",
      ref: "command:python -m unittest tests.auth.test_session -v",
      quote: "Ran 2 tests ... OK",
    },
  ],
});
if (!updated.output.includes("已更新")) throw new Error("第二次 memory_remember 没有按更新处理");

const secondRecall = cli([
  "invoke",
  "memory_recall",
  '{"id":"concepts/tests/session-test-entry"}',
]);
if (!secondRecall.output.includes("tests/auth/test_session.py")) {
  throw new Error("更新后的记忆没有返回新测试入口");
}
if (secondRecall.output.includes("测试文件：`tests/test_session.py`")) {
  throw new Error("更新后的记忆仍保留旧测试入口");
}
const projectId = firstRecall.output.match(/项目：([^\s·]+)/)?.[1];
if (!projectId) throw new Error("memory_recall 输出里没有项目 ID");

log("# 4. 删除能力验证（唯一需要人工审批的记忆操作）");
remember({
  id: "concepts/tests/delete-probe",
  type: "Temporary",
  category: "unconfirmed",
  title: "删除探针",
  description: "仅用于验证 memory_delete",
  tags: ["temporary"],
  checkedAt: new Date().toISOString(),
  scope: "login_demo 样本工作区",
  body: "这条记录写入后立即删除。",
  sources: [{ kind: "tool_output", ref: "script:scripts/assignment1/run.mjs", quote: "写入删除探针后立即删除" }],
});
const pendingDelete = cli([
  "invoke",
  "memory_delete",
  '{"id":"concepts/tests/delete-probe"}',
]);
const deleteApproval = approvalId(pendingDelete.output);
decideAndExecute(deleteApproval);
const deletedRecall = cli([
  "invoke",
  "memory_recall",
  '{"id":"concepts/tests/delete-probe"}',
], { allowFailure: true });
if (!deletedRecall.output.includes("MEMORY_NOT_FOUND")) {
  throw new Error("删除后仍然读到了探针概念");
}

log("# 5. 审计记录");
const audit = cli(["audit"]);
writeFileSync(auditPath, `${portable(audit.output)}\n`, "utf8");

if (projectId !== expectedProjectId) {
  throw new Error(`项目 ID 不稳定：预期 ${expectedProjectId}，实际 ${projectId}`);
}

const memoryFiles = [];
function collectFiles(directory) {
  if (!existsSync(directory)) return;
  for (const entry of readdirSync(directory, { withFileTypes: true })) {
    const absolute = join(directory, entry.name);
    if (entry.isDirectory()) collectFiles(absolute);
    else memoryFiles.push(absolute.slice(root.length + 1));
  }
}
collectFiles(expectedProjectMemory);
writeFileSync(memoryTreePath, `${memoryFiles.sort().join("\n")}\n`, "utf8");

const summary = {
  generated_at: new Date().toISOString(),
  workspace: "artifacts/assignment1/workspace/login_demo",
  initial_test_path: "tests/test_session.py",
  updated_test_path: "tests/auth/test_session.py",
  initial_command: oldCommand,
  updated_command: newCommand,
  delete_approval_id: deleteApproval,
  project_id: projectId,
  memory_files: memoryFiles.sort(),
  checks: {
    write_returned_path: true,
    write_without_approval: true,
    new_process_read: true,
    update_visible: true,
    delete_requires_approval: true,
    delete_enforced: true,
    test_exit_code: 0,
    source_provenance_recorded: true,
  },
};
writeFileSync(summaryPath, `${JSON.stringify(summary, null, 2)}\n`, "utf8");
log(`summary: ${summaryPath}`);

function projectIdForRoot(projectRoot) {
  const name = slugify(basename(projectRoot)) || "project";
  const hash = createHash("sha256").update(projectRoot).digest("hex").slice(0, 12);
  return `${name}-${hash}`;
}

function slugify(input) {
  const ascii = input
    .toLowerCase()
    .normalize("NFKD")
    .replace(/[^\w\s-]/g, "")
    .trim()
    .replace(/[\s_]+/g, "-")
    .replace(/-+/g, "-")
    .replace(/^-|-$/g, "");
  if (ascii) return ascii;
  return `concept-${createHash("sha1").update(input).digest("hex").slice(0, 8)}`;
}

function fileHash(relativePath) {
  const digest = createHash("sha256").update(readFileSync(join(workspace, relativePath))).digest("hex");
  return `${relativePath}=sha256:${digest}`;
}
