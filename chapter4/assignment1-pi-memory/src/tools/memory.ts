import { Type } from "typebox";
import type { ManagedTool } from "../domain.js";
import {
  memoryCategoryLabel,
  memorySourceKindLabel,
  type MemoryCategory,
  type MemorySource,
  type OkfMemory,
} from "../memory.js";
import { integer, optionalText, text } from "./args.js";

/**
 * 长期记忆的三件工具。它们和十件仓库工具一样注册进 ToolRegistry、过 PolicyEngine 与 ToolRuntime：
 * 读要 memory:read，写要 memory:write，调用照常落审计。
 * 写入/更新默认直接执行；只有不可逆删除默认要求人工确认。
 *
 * 与仓库工具的区别只有一个：它们读写的不是 sandbox.root 那个仓库，而是一份独立的 OKF bundle，
 * 所以不经沙箱的仓库路径校验，路径安全由 OkfMemory 自己保证。
 */
export function createMemoryTools(
  memory: OkfMemory,
  options: { writeRequiresConfirmation: boolean; deleteRequiresConfirmation: boolean },
): ManagedTool[] {
  return [
    createMemoryRecallTool(memory),
    createMemoryRememberTool(memory, options.writeRequiresConfirmation),
    createMemoryDeleteTool(memory, options.deleteRequiresConfirmation),
  ];
}

export function createMemoryRecallTool(memory: OkfMemory): ManagedTool {
  return {
    metadata: {
      internalName: "memory_recall",
      description:
        "回读长期记忆（OKF 知识包）。给 id 读某个概念的全文；给 query 按关键词检索；都不给就列出已记住的概念摘要。" +
        "开工前系统提示词里已经有记忆目录，需要细节时再用它取全文。",
      version: "2.0.0",
      parameters: Type.Object(
        {
          id: Type.Optional(Type.String({
            description: "概念 ID，例如 concepts/login-flow。给了它就返回该概念全文；与 query 二选一，同时给以 id 为准",
            minLength: 1,
          })),
          query: Type.Optional(Type.String({
            description: "检索关键词，匹配标题、描述、标签与正文；不给就列出全部概念的摘要",
            minLength: 1,
          })),
          limit: Type.Optional(
            Type.Number({ description: "最多返回多少条摘要，默认 20，上限 100", minimum: 1, maximum: 100 }),
          ),
        },
        { additionalProperties: false },
      ),
      risk: "read",
      permissions: ["memory:read"],
      requiresConfirmation: false,
      timeoutMs: 5_000,
      maxRetries: 2,
      idempotent: true,
      source: "local",
    },
    async handler({ args }) {
      const id = optionalText(args, "id");
      if (id) {
        const concept = memory.read(id);
        return [
          `# ${concept.title}`,
          `概念 ID：${concept.id} · 项目：${concept.projectId} · 记忆类别：${memoryCategoryLabel(concept.category)}` +
            ` · OKF 类型：${concept.type}` +
            (concept.tags.length ? ` · 标签：${concept.tags.join(", ")}` : "") +
            (concept.generatedAt ? ` · 生成于 ${concept.generatedAt}` : ""),
          concept.description ? `描述：${concept.description}` : "",
          concept.sources.length ? `来源：${formatSources(concept.sources)}` : "",
          concept.checkedAt ? `检查时间：${concept.checkedAt}` : "",
          concept.scope ? `适用范围：${concept.scope}` : "",
          concept.codeVersion ? `代码版本：${concept.codeVersion}` : "",
          concept.fileHashes.length ? `文件快照：${concept.fileHashes.join("；")}` : "",
          `文件：${concept.path}`,
          "",
          concept.body.trim(),
        ]
          .filter((line) => line !== "")
          .join("\n");
      }
      const limit = integer(args, "limit", 20);
      const query = optionalText(args, "query");
      const hits = memory.search(query, limit);
      const all = memory.list();
      if (all.length === 0) {
        return "长期记忆还是空的。读到值得跨 Run 记住的事实时，用 memory_remember 写一个概念进来。";
      }
      if (hits.length === 0) {
        return `记忆里有 ${all.length} 个概念，但没有命中「${query}」。换个关键词，或者用 memory_recall 不带参数看全量摘要。`;
      }
      return [
        `项目 ${memory.projectId} 的记忆里有 ${all.length} 个概念，命中 ${hits.length} 个：`,
        ...hits.map(
          (meta) =>
            `- [${meta.id}] ${meta.title} · ${memoryCategoryLabel(meta.category)} · ${meta.type}` +
            `${meta.description ? ` · ${meta.description}` : ""}` +
            (meta.sources.length ? ` · 来源：${formatSources(meta.sources)}` : ""),
        ),
        "读全文：memory_recall id=<概念ID>。",
      ].join("\n");
    },
  };
}

export function createMemoryRememberTool(memory: OkfMemory, writeRequiresConfirmation: boolean): ManagedTool {
  return {
    metadata: {
      internalName: "memory_remember",
      description:
        "把一个跨 Run 值得记住的概念写进长期记忆（OKF 知识包），已存在则更新。" +
        "必须区分 requirement（明确要求）、fact（验证事实）、inference（推断）和 unconfirmed（待确认信息）；" +
        "写进去的内容要来自实际来源，不要凭印象编。",
      version: "2.0.0",
      parameters: Type.Object(
        {
          id: Type.Optional(
            Type.String({
              description: "概念 ID，例如 concepts/login-flow；不给我就从 title 生成。要更新已有概念就传同一个 id",
              minLength: 1,
            }),
          ),
          type: Type.String({
            description: "OKF 概念类型，例如 Code Concept / Architecture / Glossary / Playbook；OKF 只要求它非空",
            minLength: 1,
          }),
          category: Type.Union(
            [
              Type.Literal("requirement", { description: "项目维护者明确提出、在适用范围内必须遵守的要求" }),
              Type.Literal("fact", { description: "已在指定环境与代码现场验证的事实，必须附代码版本或文件哈希" }),
              Type.Literal("inference", { description: "模型推断，只能用于安排检查，不能当作已确认原因" }),
              Type.Literal("unconfirmed", { description: "来源提到但尚未核对的信息，暂不据此执行" }),
            ],
            { description: "这条知识的认识论类别，决定后续怎样使用" },
          ),
          title: Type.String({ description: "概念标题，一句话说清这是什么", minLength: 1 }),
          description: Type.Optional(Type.String({ description: "一句话摘要，进记忆目录用", minLength: 1 })),
          tags: Type.Optional(
            Type.Array(Type.String({ description: "单个标签", minLength: 1 }), {
              description: "标签列表，便于以后检索",
              maxItems: 12,
            }),
          ),
          sources: Type.Array(
            Type.Object(
              {
                kind: Type.Union(
                  [
                    Type.Literal("user", { description: "用户原始提问/指令，ref 写会话或消息 ID，quote 保留原文" }),
                    Type.Literal("repository", { description: "仓库文件，ref 写到 file:line" }),
                    Type.Literal("tool_output", { description: "工具输出，ref 写命令、测试或 Trace，quote 保留关键结果" }),
                    Type.Literal("external", { description: "外部网页、文档或服务，ref 写 URL/文档 ID" }),
                    Type.Literal("model", { description: "模型自己的推断，不能单独作为 fact 的验证依据" }),
                  ],
                  { description: "来源类别" },
                ),
                ref: Type.String({
                  description: "可定位引用，例如 conversation:turn-3、README.md:15、command:pytest、https://...",
                  minLength: 1,
                }),
                quote: Type.Optional(
                  Type.String({
                    description: "可选原文片段；用户要求与工具输出建议保留关键原话",
                    minLength: 1,
                  }),
                ),
              },
              { additionalProperties: false },
            ),
            {
              description: "至少一条可回溯来源，并区分用户、仓库、工具输出、外部资料与模型推断",
              minItems: 1,
              maxItems: 20,
            },
          ),
          checkedAt: Type.String({
            description: "检查/观察到这条知识的时间，ISO 8601 且带时区，例如 2026-12-10T12:00:00Z",
            minLength: 1,
          }),
          scope: Type.Optional(
            Type.String({
              description: "可选适用范围，例如分支、运行环境或样本仓库；项目 ID 已自动记录",
              minLength: 1,
            }),
          ),
          codeVersion: Type.Optional(
            Type.String({
              description: "fact 可用的代码版本；它和 fileHashes 对 fact 至少提供一个",
              minLength: 1,
            }),
          ),
          fileHashes: Type.Optional(
            Type.Array(
              Type.String({
                description: "文件快照，建议写成 path=sha256:<hex>",
                minLength: 1,
              }),
              { description: "fact 可用的文件哈希列表；它与 codeVersion 至少提供一个", maxItems: 50 },
            ),
          ),
          body: Type.String({
            description: "概念正文（Markdown）。写清：是什么、在哪里（文件与行号级依据）、有什么坑、和谁相关",
            minLength: 1,
          }),
          resource: Type.Optional(Type.String({ description: "可选：这个概念对应的外部 URI 或 bundle 内路径", minLength: 1 })),
          status: Type.Optional(Type.String({ description: "可选生命周期：draft / stable / deprecated", minLength: 1 })),
        },
        { additionalProperties: false },
      ),
      risk: "write",
      permissions: ["memory:write"],
      requiresConfirmation: writeRequiresConfirmation,
      timeoutMs: 5_000,
      maxRetries: 0,
      idempotent: false,
      source: "local",
    },
    async handler({ args, context }) {
      const result = memory.remember({
        id: optionalText(args, "id"),
        type: text(args, "type"),
        category: text(args, "category") as MemoryCategory,
        title: text(args, "title"),
        description: optionalText(args, "description"),
        tags: Array.isArray(args.tags) ? (args.tags as string[]) : undefined,
        sources: Array.isArray(args.sources) ? (args.sources as MemorySource[]) : [],
        checkedAt: text(args, "checkedAt"),
        scope: optionalText(args, "scope"),
        codeVersion: optionalText(args, "codeVersion"),
        fileHashes: Array.isArray(args.fileHashes) ? (args.fileHashes as string[]) : undefined,
        body: text(args, "body"),
        resource: optionalText(args, "resource"),
        status: optionalText(args, "status"),
        generatedBy: `${context.agentName}/2.0.0`,
      });
      return (
        `${result.created ? "已记住" : "已更新"}概念 ${result.id}\n` +
        `项目：${memory.projectId}\n` +
        `记忆类别：${memoryCategoryLabel(text(args, "category") as MemoryCategory)}\n` +
        `落盘：${result.path}\n` +
        `index.md 与 log.md 已同步；下一次 Run 开工前会自动回读。`
      );
    },
  };
}

export function createMemoryDeleteTool(memory: OkfMemory, deleteRequiresConfirmation: boolean): ManagedTool {
  return {
    metadata: {
      internalName: "memory_delete",
      description:
        "删除项目长期记忆中的一个概念。只删除当前项目 OKF 知识包内的概念文件，" +
        "并同步重建 index.md、追加 log.md 的 Deletion 记录。",
      version: "2.0.0",
      parameters: Type.Object(
        {
          id: Type.String({
            description: "概念 ID，例如 concepts/login-flow；必须是 bundle 内的相对路径",
            minLength: 1,
          }),
        },
        { additionalProperties: false },
      ),
      risk: "write",
      permissions: ["memory:write"],
      requiresConfirmation: deleteRequiresConfirmation,
      timeoutMs: 5_000,
      maxRetries: 0,
      idempotent: false,
      source: "local",
    },
    async handler({ args }) {
      const result = memory.delete(text(args, "id"));
      return (
        `已删除概念 ${result.id}\n` +
        `项目：${memory.projectId}\n` +
        `删除文件：${result.path}\n` +
        `index.md 已重建，log.md 已记录 Deletion。`
      );
    },
  };
}

function formatSources(sources: MemorySource[]): string {
  return sources
    .map((source) => {
      const quote = source.quote ? `，原文：${JSON.stringify(source.quote)}` : "";
      return `${memorySourceKindLabel(source.kind)}（${source.ref}${quote}）`;
    })
    .join("；");
}
