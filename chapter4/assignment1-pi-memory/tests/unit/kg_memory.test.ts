import { existsSync, mkdirSync, mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { parseFrontmatter } from "../../src/memory.js";
import { renderSystemPrompt } from "../../src/pi/prompt-client.js";
import { createWorkspaceHarness } from "./helpers/workspace.js";

/** 一份跨 Run 值得记住的概念：登录主链 + 一条“不能照搬到生产”的事实。 */
const LOGIN_CONCEPT = {
  id: "concepts/login-flow",
  type: "Code Concept",
  category: "fact" as const,
  title: "登录调用链",
  description: "从路由到假数据库的登录主链",
  tags: ["auth", "login"],
  sources: [
    {
      kind: "user" as const,
      ref: "conversation:user-turn-1",
      quote: "记住登录调用链，并标明哪些结论不能照搬到生产",
    },
    { kind: "repository" as const, ref: "samples/1_login_demo/README.md:1" },
    { kind: "repository" as const, ref: "src/routes/login.ts:1" },
  ],
  checkedAt: "2026-12-10T12:00:00Z",
  scope: "fixture:login_demo",
  codeVersion: "fixture-v1",
  body:
    "# 调用链\n\n" +
    "请求经 `src/routes/login.ts` 进入中间件，再交给 Service 与仓储层，底层是内存假数据库。\n\n" +
    "# 不能照搬到生产\n\n" +
    "仓储用的是内存假库，没有真实持久化；生产接入时要替换这一层。",
};

describe("长期记忆（OKF）", () => {
  it("memory_remember 把概念落成合法 OKF 文档，并同步 index.md / log.md", async () => {
    const harness = createWorkspaceHarness();
    const result = await harness.invoke("memory_remember", LOGIN_CONCEPT);
    expect(result.ok).toBe(true);

    const file = join(harness.platform.memory.bundle, "concepts/login-flow.md");
    expect(existsSync(file)).toBe(true);
    const parsed = parseFrontmatter(readFileSync(file, "utf8"));
    // OKF 的硬要求：frontmatter 可解析且 type 非空。
    expect(parsed.frontmatter?.type).toBe("Code Concept");
    expect(parsed.frontmatter?.category).toBe("fact");
    expect(parsed.frontmatter?.checked_at).toBe("2026-12-10T12:00:00Z");
    expect(parsed.frontmatter?.code_version).toBe("fixture-v1");
    expect(parsed.frontmatter?.project).toBe(harness.platform.memory.projectId);
    expect(parsed.frontmatter?.sources).toEqual(LOGIN_CONCEPT.sources);
    expect(parsed.frontmatter?.generated).toMatchObject({ by: "codebase-agent/2.0.0" });
    expect(parsed.body).toContain("不能照搬到生产");

    const index = readFileSync(join(harness.platform.memory.bundle, "index.md"), "utf8");
    expect(index).toContain("okf_version");
    expect(index).toContain("(/concepts/login-flow.md)");
    expect(index).toContain("验证事实");

    const log = readFileSync(join(harness.platform.memory.bundle, "log.md"), "utf8");
    expect(log).toMatch(/^#\s+\S+/m);
    expect(log).toMatch(/^##\s+\d{4}-\d{2}-\d{2}\s*$/m);
    expect(log).toContain("**Creation**");

    expect(harness.platform.memory.validate().ok).toBe(true);
  });

  it("memory_recall 支持 query 检索与 id 读全文", async () => {
    const harness = createWorkspaceHarness();
    await harness.invoke("memory_remember", LOGIN_CONCEPT);

    const byQuery = await harness.invoke("memory_recall", { query: "登录" });
    expect(byQuery.ok).toBe(true);
    expect(String(byQuery.content)).toContain("concepts/login-flow");
    expect(String(byQuery.content)).toContain("登录调用链");

    const byId = await harness.invoke("memory_recall", { id: "concepts/login-flow" });
    expect(String(byId.content)).toContain("不能照搬到生产");
    expect(String(byId.content)).toContain("Code Concept");
    expect(String(byId.content)).toContain("记忆类别：验证事实");
    expect(String(byId.content)).toContain("检查时间：2026-12-10T12:00:00Z");
    expect(String(byId.content)).toContain("samples/1_login_demo/README.md:1");
    expect(String(byId.content)).toContain("用户原始提问");
    expect(String(byId.content)).toContain("仓库文件");
    expect(String(byId.content)).toContain(harness.platform.memory.projectId);
  });

  it("目录穿越被契约层拦下，空 type 被记忆模块拒绝", async () => {
    const harness = createWorkspaceHarness();

    const escape = await harness.invoke("memory_recall", { id: "../../etc/passwd" });
    expect(escape.ok).toBe(false);
    expect(escape.code).toBe("CONTRACT_MEMORY_ID_ESCAPE");

    const blankType = await harness.invoke("memory_remember", {
      ...LOGIN_CONCEPT,
      id: "concepts/blank",
      type: "   ",
    });
    expect(blankType.ok).toBe(false);
    expect(blankType.code).toBe("MEMORY_INVALID");

    const missingSource = await harness.invoke("memory_remember", {
      ...LOGIN_CONCEPT,
      id: "concepts/no-source",
      sources: [],
    });
    expect(missingSource.ok).toBe(false);
    expect(missingSource.code).toBe("INVALID_ARGUMENT");
  });

  it("开跑前的系统提示词带上长期记忆摘要", async () => {
    const harness = createWorkspaceHarness();
    await harness.invoke("memory_remember", LOGIN_CONCEPT);

    const bundle = await renderSystemPrompt(harness.config, harness.context(), harness.platform.memory);
    expect(bundle.prompt).toContain("## 长期记忆（OKF 知识包）");
    expect(bundle.prompt).toContain("登录调用链");
    expect(bundle.prompt).toContain("/concepts/login-flow.md");
    expect(bundle.prompt).toContain("验证事实");
    expect(bundle.memory?.concepts).toBe(1);
  });

  it("跨会话回读：Run A 写进去，Run B 不重读代码也能取回来", async () => {
    const root = mkdtempSync(join(tmpdir(), "okf-memory-"));
    const workspace = join(root, "repo");
    const sharedBundle = join(root, "memory");
    mkdirSync(workspace, { recursive: true });
    const runA = createWorkspaceHarness({ memoryBundle: sharedBundle, workspace });
    const written = await runA.invoke("memory_remember", LOGIN_CONCEPT);
    expect(written.ok).toBe(true);

    // 新开一个 platform 实例＝新的一次 Run：只有共享的 OKF bundle 把知识带过去。
    const runB = createWorkspaceHarness({ memoryBundle: sharedBundle, workspace });
    expect(runB.platform.memory.projectId).toBe(runA.platform.memory.projectId);
    expect(runB.platform.memory.digest().text).toContain("登录调用链");

    const recall = await runB.invoke("memory_recall", { query: "登录" });
    expect(recall.ok).toBe(true);
    expect(String(recall.content)).toContain("concepts/login-flow");
  });

  it("按项目隔离：同一记忆根目录下，不同工作区互相看不到", async () => {
    const memoryBundle = mkdtempSync(join(tmpdir(), "okf-memory-shared-"));
    const runA = createWorkspaceHarness({ memoryBundle });
    const runB = createWorkspaceHarness({ memoryBundle });

    await runA.invoke("memory_remember", LOGIN_CONCEPT);
    expect(runA.platform.memory.digest().text).toContain("登录调用链");
    expect(runB.platform.memory.digest().text).toBe("");
    expect(runA.platform.memory.bundle).not.toBe(runB.platform.memory.bundle);
  });

  it("memory_delete 删除概念文件并同步 index/log", async () => {
    const harness = createWorkspaceHarness();
    await harness.invoke("memory_remember", LOGIN_CONCEPT);
    const file = join(harness.platform.memory.bundle, "concepts/login-flow.md");
    expect(existsSync(file)).toBe(true);

    const deleted = await harness.approveAndRun("memory_delete", { id: "concepts/login-flow" });
    expect(deleted.ok).toBe(true);
    expect(String(deleted.content)).toContain("已删除概念");
    expect(existsSync(file)).toBe(false);
    expect(readFileSync(join(harness.platform.memory.bundle, "index.md"), "utf8")).not.toContain(
      "/concepts/login-flow.md",
    );
    expect(readFileSync(join(harness.platform.memory.bundle, "log.md"), "utf8")).toContain("**Deletion**");

    const recall = await harness.invoke("memory_recall", { id: "concepts/login-flow" });
    expect(recall.ok).toBe(false);
    expect(recall.code).toBe("MEMORY_NOT_FOUND");
  });

  it("写入和更新不要求人工审批，删除仍然要求审批", async () => {
    const harness = createWorkspaceHarness();
    expect(harness.config.memory.writeRequiresConfirmation).toBe(false);
    expect(harness.config.memory.deleteRequiresConfirmation).toBe(true);

    const written = await harness.invoke("memory_remember", LOGIN_CONCEPT);
    expect(written.ok).toBe(true);
    expect(written.approvalId).toBeUndefined();

    const updated = await harness.invoke("memory_remember", {
      ...LOGIN_CONCEPT,
      checkedAt: "2026-12-10T12:05:00Z",
      body: `${LOGIN_CONCEPT.body}\n\n补充：再次核对当前源码与测试入口。`,
    });
    expect(updated.ok).toBe(true);
    expect(String(updated.content)).toContain("已更新");
    expect(updated.approvalId).toBeUndefined();

    const pendingDelete = await harness.invoke("memory_delete", { id: LOGIN_CONCEPT.id });
    expect(pendingDelete.ok).toBe(false);
    expect(pendingDelete.code).toBe("APPROVAL_REQUIRED");
    expect(pendingDelete.approvalId).toBeDefined();
  });

  it("验证事实必须带代码版本或文件哈希，推断可以先不带快照", async () => {
    const harness = createWorkspaceHarness();

    const factWithoutSnapshot = await harness.invoke("memory_remember", {
      ...LOGIN_CONCEPT,
      id: "concepts/fact-no-snapshot",
      codeVersion: undefined,
      fileHashes: [],
    });
    expect(factWithoutSnapshot.ok).toBe(false);
    expect(factWithoutSnapshot.code).toBe("CONTRACT_MEMORY_FACT_WITHOUT_SNAPSHOT");

    const modelOnlyFact = await harness.invoke("memory_remember", {
      ...LOGIN_CONCEPT,
      id: "concepts/model-only-fact",
      sources: [{ kind: "model", ref: "agent:step-8", quote: "我认为缓存是根因" }],
    });
    expect(modelOnlyFact.ok).toBe(false);
    expect(modelOnlyFact.code).toBe("CONTRACT_MEMORY_FACT_WITHOUT_VERIFIABLE_SOURCE");

    const inference = await harness.invoke("memory_remember", {
      ...LOGIN_CONCEPT,
      id: "concepts/cache-inference",
      category: "inference",
      title: "缓存可能影响退出登录",
      sources: [
        { kind: "model", ref: "agent:step-8", quote: "缓存可能影响退出登录" },
        { kind: "repository", ref: "src/services/auth-service.ts:1" },
      ],
      codeVersion: undefined,
      body: "这只是待检查的推断：缓存层可能影响退出登录，需要先读代码验证。",
    });
    expect(inference.ok).toBe(true);
  });

  it("非法类别和非法检查时间在契约层被拒绝", async () => {
    const harness = createWorkspaceHarness();

    const badCategory = await harness.invoke("memory_remember", {
      ...LOGIN_CONCEPT,
      id: "concepts/bad-category",
      category: "rumor",
    });
    expect(badCategory.ok).toBe(false);
    expect(badCategory.code).toBe("INVALID_ARGUMENT");

    const badCheckedAt = await harness.invoke("memory_remember", {
      ...LOGIN_CONCEPT,
      id: "concepts/bad-time",
      checkedAt: "昨天",
    });
    expect(badCheckedAt.ok).toBe(false);
    expect(badCheckedAt.code).toBe("CONTRACT_MEMORY_CHECKED_AT_INVALID");
  });
});
