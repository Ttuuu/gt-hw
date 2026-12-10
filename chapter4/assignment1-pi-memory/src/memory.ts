import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readdirSync, readFileSync, realpathSync, statSync, unlinkSync, writeFileSync } from "node:fs";
import { basename, dirname, isAbsolute, join, relative, resolve } from "node:path";
import { parse as parseYaml, stringify as stringifyYaml } from "yaml";
import type { MemoryConfig } from "./config.js";
import { ToolRuntimeError } from "./domain.js";

/** OKF 的两个保留文件名：任何一层出现它们都不是概念文档。 */
const RESERVED = new Set(["index.md", "log.md"]);
/** 只看目录名字，跳过依赖与构建产物——它们不是人写下的知识。 */
const SKIP_DIRS = new Set([".git", "node_modules", "dist", "build", ".next", "coverage"]);

/**
 * OKF 的 type 回答“这是什么文档”，category 回答“这条知识有多确定、能怎样使用”。
 * 两者不能互相替代：Code Concept 可能是 requirement，也可能是 inference。
 */
export const MEMORY_CATEGORIES = ["requirement", "fact", "inference", "unconfirmed"] as const;
export type MemoryCategory = (typeof MEMORY_CATEGORIES)[number];
export type StoredMemoryCategory = MemoryCategory | "unclassified";

const MEMORY_CATEGORY_LABELS: Record<StoredMemoryCategory, string> = {
  requirement: "明确要求",
  fact: "验证事实",
  inference: "推断",
  unconfirmed: "待确认信息",
  unclassified: "未分类",
};

export function isMemoryCategory(value: unknown): value is MemoryCategory {
  return typeof value === "string" && (MEMORY_CATEGORIES as readonly string[]).includes(value);
}

export function memoryCategoryLabel(value: StoredMemoryCategory): string {
  return MEMORY_CATEGORY_LABELS[value];
}

/** 来源类别回答“这条依据从哪里来”，比单独一个文件路径更能防止把模型推断当成用户要求。 */
export const MEMORY_SOURCE_KINDS = ["user", "repository", "tool_output", "external", "model", "legacy"] as const;
export type MemorySourceKind = (typeof MEMORY_SOURCE_KINDS)[number];

export interface MemorySource {
  kind: MemorySourceKind;
  /** 可定位引用：user turn、file:line、command/trace、URL 等。 */
  ref: string;
  /** 可选原文片段；用户要求与工具输出尤其建议保留。 */
  quote?: string;
}

const MEMORY_SOURCE_KIND_LABELS: Record<MemorySourceKind, string> = {
  user: "用户原始提问",
  repository: "仓库文件",
  tool_output: "工具输出",
  external: "外部资料",
  model: "模型生成",
  legacy: "旧版来源",
};

export function isMemorySourceKind(value: unknown): value is MemorySourceKind {
  return typeof value === "string" && (MEMORY_SOURCE_KINDS as readonly string[]).includes(value);
}

export function memorySourceKindLabel(value: MemorySourceKind): string {
  return MEMORY_SOURCE_KIND_LABELS[value];
}

export interface MemoryConceptMeta {
  /** 概念 ID = bundle 内相对路径去掉 .md，例如 concepts/login-flow。 */
  id: string;
  /** 记忆所属项目。项目 ID 由工作区真实路径生成，不使用 session id。 */
  projectId: string;
  type: string;
  category: StoredMemoryCategory;
  title: string;
  description: string;
  tags: string[];
  sources: MemorySource[];
  checkedAt?: string;
  scope?: string;
  codeVersion?: string;
  fileHashes: string[];
  generatedAt?: string;
  /** 概念文件在磁盘上的绝对路径。 */
  path: string;
}

export interface MemoryConcept extends MemoryConceptMeta {
  body: string;
  frontmatter: Record<string, unknown>;
}

export interface RememberInput {
  /** 概念 ID，例如 concepts/login-flow；不给我就从 title 生成一个。 */
  id?: string;
  type: string;
  /** 这条知识的认识论类别，决定下次能把它当约束、事实、线索还是待核对信息。 */
  category: MemoryCategory;
  title: string;
  description?: string;
  tags?: string[];
  /** 必须附来源：区分用户原始提问、仓库、工具输出、外部资料和模型推断。 */
  sources: MemorySource[];
  /** 检查/观察到这条知识的时间，使用 ISO 8601；它不等于文件生成时间。 */
  checkedAt: string;
  /** 适用范围，例如分支、运行环境或样本仓库。项目 ID 已自动记录。 */
  scope?: string;
  /** 验证事实所对应的代码版本；与 fileHashes 至少提供一个。 */
  codeVersion?: string;
  /** 验证事实所对应的文件快照，例如 src/app.ts=sha256:...。 */
  fileHashes?: string[];
  resource?: string;
  status?: string;
  body: string;
  /** OKF actor 约定，例如 codebase-agent/2.0.0。 */
  generatedBy: string;
  /** 不给我就用当前时间。 */
  at?: string;
}

export interface MemoryDigest {
  concepts: number;
  chars: number;
  text: string;
}

export interface MemoryValidation {
  ok: boolean;
  concepts: number;
  errors: string[];
  warnings: string[];
}

/**
 * OKF v0.2 长期记忆。bundle 是一份独立于仓库工作区的目录：
 * 概念是带 YAML frontmatter 的 Markdown，根目录维护 index.md（渐进披露）与 log.md（变更历史）。
 *
 * 模块只做三件事：读、写、校验。它不碰模型、不碰审批——那两件事分别属于提示词与 ToolRuntime。
 */
export class OkfMemory {
  readonly bundle: string;
  readonly projectId: string;
  readonly projectRoot: string;

  constructor(private readonly config: MemoryConfig, projectRoot: string) {
    this.projectRoot = realpathSync(resolve(projectRoot));
    this.projectId = projectIdForRoot(this.projectRoot);
    this.bundle = join(resolve(config.bundle), "projects", this.projectId);
  }

  get enabled(): boolean {
    return this.config.enabled;
  }

  /** 列出全部概念。bundle 不存在或没开记忆时返回空数组，绝不因为“还没记忆”而报错。 */
  list(): MemoryConceptMeta[] {
    if (!this.config.enabled || !existsSync(this.bundle)) return [];
    return this.walk()
      .map((path) => this.metaOf(path))
      .filter((meta): meta is MemoryConceptMeta => meta !== undefined)
      .sort((left, right) => left.id.localeCompare(right.id));
  }

  /**
   * 检索：标题命中权重最高，其次描述/标签，最后正文。query 为空时等价于列出全部。
   * 只返回摘要，正文交给 read(id)。
   */
  search(query: string | undefined, limit = 20): MemoryConceptMeta[] {
    const all = this.list();
    const needle = (query ?? "").trim().toLowerCase();
    if (needle === "") return all.slice(0, limit);
    const scored: Array<{ meta: MemoryConceptMeta; score: number }> = [];
    for (const meta of all) {
      let score = 0;
      if (meta.title.toLowerCase().includes(needle)) score += 3;
      if (meta.description.toLowerCase().includes(needle)) score += 2;
      if (meta.tags.some((tag) => tag.toLowerCase().includes(needle))) score += 2;
      if (meta.type.toLowerCase().includes(needle)) score += 1;
      if (meta.category.includes(needle) || memoryCategoryLabel(meta.category).includes(needle)) score += 2;
      if (
        meta.sources.some(
          (source) =>
            source.ref.toLowerCase().includes(needle) ||
            memorySourceKindLabel(source.kind).includes(needle),
        )
      ) {
        score += 2;
      }
      if (score === 0 && this.read(meta.id).body.toLowerCase().includes(needle)) score = 1;
      if (score > 0) scored.push({ meta, score });
    }
    return scored
      .sort((left, right) => right.score - left.score || left.meta.id.localeCompare(right.meta.id))
      .slice(0, limit)
      .map((item) => item.meta);
  }

  /** 按概念 ID 读全文。 */
  read(id: string): MemoryConcept {
    const path = this.absoluteOf(id);
    if (!existsSync(path)) {
      throw new ToolRuntimeError("MEMORY_NOT_FOUND", `记忆里没有概念 ${id}；先用 memory_recall 看有哪些概念`);
    }
    const raw = readFileSync(path, "utf8");
    const parsed = parseFrontmatter(raw);
    if (parsed.error) throw new ToolRuntimeError("MEMORY_CORRUPT", `${id} 的 frontmatter 解析失败：${parsed.error}`);
    const frontmatter = parsed.frontmatter ?? {};
    if (typeof frontmatter.project === "string" && frontmatter.project !== this.projectId) {
      throw new ToolRuntimeError(
        "MEMORY_PROJECT_MISMATCH",
        `${id} 属于项目 ${frontmatter.project}，当前项目是 ${this.projectId}`,
      );
    }
    return {
      id: normalizeId(id),
      projectId: this.projectId,
      path,
      type: typeof frontmatter.type === "string" ? frontmatter.type : "",
      category: isMemoryCategory(frontmatter.category) ? frontmatter.category : "unclassified",
      title: typeof frontmatter.title === "string" ? frontmatter.title : normalizeId(id),
      description: typeof frontmatter.description === "string" ? frontmatter.description : "",
      tags: toStringList(frontmatter.tags),
      sources: parseSources(frontmatter.sources),
      checkedAt: typeof frontmatter.checked_at === "string" ? frontmatter.checked_at : undefined,
      scope: typeof frontmatter.scope === "string" ? frontmatter.scope : undefined,
      codeVersion: typeof frontmatter.code_version === "string" ? frontmatter.code_version : undefined,
      fileHashes: toStringList(frontmatter.file_hashes),
      generatedAt: actorAt(frontmatter.generated),
      body: parsed.body,
      frontmatter,
    };
  }

  /** 写入或更新一个概念，并同步 index.md 与 log.md。 */
  remember(input: RememberInput): { id: string; path: string; created: boolean } {
    this.assertEnabled();
    if (!input.type || input.type.trim() === "") {
      throw new ToolRuntimeError("MEMORY_INVALID", "OKF 概念必须有非空的 type");
    }
    if (!isMemoryCategory(input.category)) {
      throw new ToolRuntimeError(
        "MEMORY_INVALID",
        "记忆 category 必须是 requirement、fact、inference 或 unconfirmed",
      );
    }
    if (!input.title || input.title.trim() === "") {
      throw new ToolRuntimeError("MEMORY_INVALID", "概念需要有 title");
    }
    if (!input.body || input.body.trim() === "") {
      throw new ToolRuntimeError("MEMORY_INVALID", "概念正文不能为空；没有内容的记忆不是记忆");
    }
    const rawSources = Array.isArray(input.sources) ? input.sources : [];
    const sources = normalizeSources(rawSources);
    if (sources.length === 0 || sources.length !== rawSources.length) {
      throw new ToolRuntimeError("MEMORY_INVALID", "概念必须至少附一条来源，且每条来源要包含合法 kind 与非空 ref");
    }
    if (!isIsoTimestamp(input.checkedAt)) {
      throw new ToolRuntimeError("MEMORY_INVALID", "checkedAt 必须是带时区的 ISO 8601 时间，例如 2026-12-10T12:00:00Z");
    }
    const fileHashes = (input.fileHashes ?? []).map((item) => item.trim()).filter(Boolean);
    if (input.category === "fact" && !input.codeVersion?.trim() && fileHashes.length === 0) {
      throw new ToolRuntimeError(
        "MEMORY_INVALID",
        "验证事实必须附 codeVersion 或至少一条 fileHashes，说明是在哪个代码现场验证的",
      );
    }
    if (
      input.category === "fact" &&
      !sources.some((source) => ["repository", "tool_output", "external"].includes(source.kind))
    ) {
      throw new ToolRuntimeError(
        "MEMORY_INVALID",
        "验证事实不能只有用户陈述或模型生成来源，至少要有仓库文件、工具输出或外部资料",
      );
    }

    const id = normalizeId(input.id && input.id.trim() !== "" ? input.id : `concepts/${slugify(input.title)}`);
    const path = this.absoluteOf(id);
    const created = !existsSync(path);
    const frontmatter: Record<string, unknown> = {
      type: input.type.trim(),
      category: input.category,
      title: input.title.trim(),
      project: this.projectId,
      checked_at: input.checkedAt,
    };
    if (input.description?.trim()) frontmatter.description = input.description.trim();
    if (input.tags?.length) frontmatter.tags = input.tags.map((tag) => tag.trim()).filter(Boolean);
    if (input.resource?.trim()) frontmatter.resource = input.resource.trim();
    if (input.status?.trim()) frontmatter.status = input.status.trim();
    if (input.scope?.trim()) frontmatter.scope = input.scope.trim();
    if (input.codeVersion?.trim()) frontmatter.code_version = input.codeVersion.trim();
    if (fileHashes.length > 0) frontmatter.file_hashes = fileHashes;
    frontmatter.sources = sources;
    frontmatter.generated = { by: input.generatedBy, at: input.at ?? new Date().toISOString() };

    mkdirSync(dirname(path), { recursive: true });
    writeFileSync(path, renderConcept(frontmatter, input.body), "utf8");
    this.rebuildIndex();
    this.appendLog(created ? "Creation" : "Update", id, String(frontmatter.title), String(frontmatter.type));
    return { id, path, created };
  }

  /** 真正删除一个概念文件，并同步重建目录、追加删除日志。 */
  delete(id: string): { id: string; path: string; title: string; type: string } {
    this.assertEnabled();
    const normalized = normalizeId(id);
    const concept = this.read(normalized);
    unlinkSync(concept.path);
    this.rebuildIndex();
    this.appendLog("Deletion", concept.id, concept.title, concept.type);
    return { id: concept.id, path: concept.path, title: concept.title, type: concept.type };
  }

  /**
   * 开跑前注入系统提示词的那段摘要：只放「标题 + 概念 ID + 一句描述」。
   * 全文不进提示词——那会把 token 预算烧在模型这趟根本用不上的概念上。
   */
  digest(limit = this.config.recallLimit, maxChars = this.config.recallChars): MemoryDigest {
    if (!this.config.enabled) return { concepts: 0, chars: 0, text: "" };
    const all = this.list();
    if (all.length === 0) return { concepts: 0, chars: 0, text: "" };
    const shown = all.slice(0, Math.max(limit, 0));
    const lines = shown.map((meta) => {
      const description = meta.description ? ` · ${meta.description}` : "";
      return `- [${meta.title}](/${meta.id}.md) · ${memoryCategoryLabel(meta.category)} · ${meta.type}${description}`;
    });
    const header = `已记住 ${all.length} 个概念${shown.length < all.length ? `（下面是前 ${shown.length} 个）` : ""}：`;
    const footer = "用 memory_recall id=<概念ID> 读全文；发现新事实用 memory_remember 写回来。";
    let text = `${header}\n${lines.join("\n")}\n${footer}`;
    if (text.length > maxChars) text = `${text.slice(0, Math.max(maxChars - 24, 0))}\n…（记忆摘要超过字符上限，已截断）`;
    return { concepts: shown.length, chars: text.length, text };
  }

  /** 最小自检：OKF 的硬规则（type 非空、根 index 声明版本、log 有日期分组）。 */
  validate(): MemoryValidation {
    const errors: string[] = [];
    const warnings: string[] = [];
    if (!this.config.enabled) return { ok: true, concepts: 0, errors, warnings };
    if (!existsSync(this.bundle)) {
      return { ok: true, concepts: 0, errors, warnings: ["记忆 bundle 尚未创建"] };
    }
    const index = join(this.bundle, "index.md");
    if (!existsSync(index)) errors.push("缺少 bundle 根 index.md");
    else {
      const parsed = parseFrontmatter(readFileSync(index, "utf8"));
      const version = parsed.frontmatter?.okf_version;
      if (!parsed.frontmatter || typeof version !== "string" || version.trim() === "") {
        errors.push("index.md 必须声明非空的 okf_version");
      }
    }
    const logPath = join(this.bundle, "log.md");
    if (!existsSync(logPath)) errors.push("缺少 log.md");
    else if (!/^##\s+\d{4}-\d{2}-\d{2}\s*$/m.test(readFileSync(logPath, "utf8"))) {
      errors.push("log.md 至少需要一个 ## YYYY-MM-DD 日期分组");
    }

    const concepts = this.list();
    for (const meta of concepts) {
      if (!meta.type) errors.push(`${meta.id}: 概念缺少非空的 type`);
      if (meta.category === "unclassified") errors.push(`${meta.id}: 概念缺少合法的 category`);
      if (!meta.checkedAt || !isIsoTimestamp(meta.checkedAt)) errors.push(`${meta.id}: 概念缺少合法的 checked_at`);
      if (meta.sources.length === 0) errors.push(`${meta.id}: 概念缺少可追溯来源`);
      if (meta.category === "fact" && !meta.codeVersion && meta.fileHashes.length === 0) {
        errors.push(`${meta.id}: 验证事实缺少 code_version 或 file_hashes`);
      }
      if (
        meta.category === "fact" &&
        !meta.sources.some((source) => ["repository", "tool_output", "external"].includes(source.kind))
      ) {
        errors.push(`${meta.id}: 验证事实缺少仓库、工具输出或外部资料来源`);
      }
      if (!meta.title) warnings.push(`${meta.id}: 建议补上 title`);
      if (!meta.description) warnings.push(`${meta.id}: 建议补上 description`);
    }
    return { ok: errors.length === 0, concepts: concepts.length, errors, warnings };
  }

  /** 重建根索引：按 type 分组，条目用 bundle 相对链接。 */
  private rebuildIndex(): void {
    const concepts = this.list();
    const groups = new Map<string, MemoryConceptMeta[]>();
    for (const meta of concepts) {
      const group = groups.get(meta.type) ?? [];
      group.push(meta);
      groups.set(meta.type, group);
    }
    const sections = [...groups.entries()]
      .sort(([left], [right]) => left.localeCompare(right))
      .map(([type, items]) => {
        const rows = items
          .sort((left, right) => left.id.localeCompare(right.id))
          .map(
            (meta) =>
              `* [${meta.title}](/${meta.id}.md) - ${memoryCategoryLabel(meta.category)}` +
              `${meta.description ? `：${meta.description}` : ""}`,
          );
        return `# ${type}\n\n${rows.join("\n")}`;
      });
    const body = [
      "# 代码库知识包",
      "",
      "由 codebase-agent 跨 Run 累积维护的 OKF v0.2 记忆。",
      "",
      ...sections,
    ].join("\n");
    writeFileSync(join(this.bundle, "index.md"), `---\nokf_version: "0.2"\n---\n\n${body}\n`, "utf8");
  }

  /** 往 log.md 追加一条，日期分组新在前；同一天就并进最上面那一组。 */
  private appendLog(action: string, id: string, title: string, type: string): void {
    const path = join(this.bundle, "log.md");
    const today = new Date().toISOString().slice(0, 10);
    const entry = `* **${action}**: [${title}](/${id}.md)（${type}）`;
    const existing = existsSync(path) ? readFileSync(path, "utf8") : "# 更新日志\n";
    const lines = existing.split("\n");
    const titleIndex = lines.findIndex((line) => /^#\s+\S+/.test(line));
    const head = titleIndex === -1 ? ["# 更新日志"] : lines.slice(0, titleIndex + 1);
    const rest = titleIndex === -1 ? [] : lines.slice(titleIndex + 1);
    const firstGroup = rest.findIndex((line) => /^##\s+/.test(line));
    let next: string[];
    if (firstGroup !== -1 && rest[firstGroup].trim() === `## ${today}`) {
      next = [...head, rest[firstGroup], "", entry, ...rest.slice(firstGroup + 1)];
    } else {
      next = [...head, "", `## ${today}`, "", entry, ...rest];
    }
    writeFileSync(path, `${next.join("\n").replace(/\n{3,}/g, "\n\n").trimEnd()}\n`, "utf8");
  }

  /** 概念 ID → bundle 内的绝对路径，顺带挡下目录穿越。 */
  private absoluteOf(id: string): string {
    const normalized = normalizeId(id);
    if (
      normalized === "" ||
      normalized.startsWith("../") ||
      normalized.includes("/../") ||
      normalized.split("/").some((segment) => RESERVED.has(`${segment}.md`) || RESERVED.has(segment))
    ) {
      throw new ToolRuntimeError("MEMORY_PATH_ESCAPE", `概念 ID ${id} 试图跳出记忆 bundle`);
    }
    const candidate = resolve(this.bundle, `${normalized}.md`);
    const rel = relative(this.bundle, candidate);
    if (rel.startsWith("..") || isAbsolute(rel)) {
      throw new ToolRuntimeError("MEMORY_PATH_ESCAPE", `概念 ID ${id} 解析到记忆 bundle 之外`);
    }
    return candidate;
  }

  private assertEnabled(): void {
    if (!this.config.enabled) {
      throw new ToolRuntimeError("MEMORY_DISABLED", "长期记忆未启用：在 config/platform.yaml 的 memory.enabled 打开它");
    }
  }

  private walk(): string[] {
    const files: string[] = [];
    const visit = (directory: string): void => {
      for (const entry of readdirSync(directory, { withFileTypes: true })) {
        if (entry.isDirectory()) {
          if (!SKIP_DIRS.has(entry.name)) visit(join(directory, entry.name));
          continue;
        }
        if (!entry.isFile() || !entry.name.endsWith(".md") || RESERVED.has(entry.name)) continue;
        files.push(join(directory, entry.name));
      }
    };
    visit(this.bundle);
    return files;
  }

  private metaOf(path: string): MemoryConceptMeta | undefined {
    try {
      if (!statSync(path).isFile()) return undefined;
      const parsed = parseFrontmatter(readFileSync(path, "utf8"));
      if (parsed.error) return undefined;
      const frontmatter = parsed.frontmatter ?? {};
      const id = relative(this.bundle, path).split("\\").join("/").replace(/\.md$/, "");
      return {
        id,
        projectId: this.projectId,
        type: typeof frontmatter.type === "string" ? frontmatter.type : "",
        title: typeof frontmatter.title === "string" ? frontmatter.title : id,
        description: typeof frontmatter.description === "string" ? frontmatter.description : "",
        tags: toStringList(frontmatter.tags),
        sources: parseSources(frontmatter.sources),
        category: isMemoryCategory(frontmatter.category) ? frontmatter.category : "unclassified",
        checkedAt: typeof frontmatter.checked_at === "string" ? frontmatter.checked_at : undefined,
        scope: typeof frontmatter.scope === "string" ? frontmatter.scope : undefined,
        codeVersion: typeof frontmatter.code_version === "string" ? frontmatter.code_version : undefined,
        fileHashes: toStringList(frontmatter.file_hashes),
        generatedAt: actorAt(frontmatter.generated),
        path,
      };
    } catch {
      return undefined;
    }
  }
}

/** 工作区真实路径 → 稳定项目 ID。新会话只要仍打开同一个目录，就会命中同一份记忆。 */
export function projectIdForRoot(projectRoot: string): string {
  const root = realpathSync(resolve(projectRoot));
  const name = slugify(basename(root)) || "project";
  const hash = createHash("sha256").update(root).digest("hex").slice(0, 12);
  return `${name}-${hash}`;
}

/** 概念 ID 归一化：去掉前导 / 与末尾 .md，统一用 / 分隔。 */
export function normalizeId(id: string): string {
  return id.trim().replace(/^\/+/, "").replace(/\/+$/, "").replace(/\.md$/i, "");
}

export function parseFrontmatter(raw: string): {
  frontmatter: Record<string, unknown> | null;
  body: string;
  error?: string;
} {
  const lines = raw.split(/\r?\n/);
  if (lines[0]?.trim() !== "---") return { frontmatter: null, body: raw };
  const closing = lines.findIndex((line, index) => index > 0 && line.trim() === "---");
  if (closing === -1) return { frontmatter: null, body: "", error: "frontmatter 块没有闭合的 ---" };
  try {
    const parsed = parseYaml(lines.slice(1, closing).join("\n"));
    if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
      return { frontmatter: null, body: lines.slice(closing + 1).join("\n"), error: "frontmatter 必须是 YAML 映射" };
    }
    return { frontmatter: parsed as Record<string, unknown>, body: lines.slice(closing + 1).join("\n").replace(/^\s*\n/, "") };
  } catch (error) {
    return {
      frontmatter: null,
      body: lines.slice(closing + 1).join("\n"),
      error: error instanceof Error ? error.message : "YAML 解析失败",
    };
  }
}

function renderConcept(frontmatter: Record<string, unknown>, body: string): string {
  return `---\n${stringifyYaml(frontmatter).trimEnd()}\n---\n\n${body.trim()}\n`;
}

function toStringList(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];
}

function normalizeSources(value: unknown): MemorySource[] {
  if (!Array.isArray(value)) return [];
  const sources: MemorySource[] = [];
  for (const item of value) {
    if (!item || typeof item !== "object" || Array.isArray(item)) continue;
    const record = item as Record<string, unknown>;
    if (!isMemorySourceKind(record.kind) || typeof record.ref !== "string" || record.ref.trim() === "") continue;
    const source: MemorySource = { kind: record.kind, ref: record.ref.trim() };
    if (typeof record.quote === "string" && record.quote.trim() !== "") source.quote = record.quote.trim();
    sources.push(source);
  }
  return sources;
}

/** 兼容早期只有字符串的来源文件；新写入统一使用带 kind 的结构。 */
function parseSources(value: unknown): MemorySource[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) => {
    if (typeof item === "string" && item.trim() !== "") {
      return [{ kind: "legacy" as const, ref: item.trim() }];
    }
    return normalizeSources([item]);
  });
}

function actorAt(value: unknown): string | undefined {
  if (value && typeof value === "object" && !Array.isArray(value)) {
    const at = (value as Record<string, unknown>).at;
    if (typeof at === "string") return at;
  }
  return undefined;
}

function isIsoTimestamp(value: string): boolean {
  return (
    /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(value) &&
    !Number.isNaN(Date.parse(value))
  );
}

function slugify(input: string): string {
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
