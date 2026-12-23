import { randomUUID } from "node:crypto";
import { mkdir, readFile, rename, writeFile } from "node:fs/promises";
import { createServer } from "node:http";
import { join } from "node:path";

import { runAgentLoop } from "@earendil-works/pi-agent-core";
import { createModels, createProvider, envApiKeyAuth } from "@earendil-works/pi-ai";
import { openAICompletionsApi } from "@earendil-works/pi-ai/compat";
import { Counter, Histogram, Registry, collectDefaultMetrics } from "prom-client";

const PROVIDER_ID = "chapter6-gateway";
const HOST = process.env.AGENT_HOST || "0.0.0.0";
const PORT = positiveInt(process.env.AGENT_PORT, 8080);
const DATA_DIR = process.env.AGENT_DATA_DIR || join(process.cwd(), "data");
const RUNS_DIR = join(DATA_DIR, "runs");
const GATEWAY_BASE_URL = normalizeGatewayBaseUrl(
  process.env.GATEWAY_BASE_URL || "http://gateway:4000",
);
const GATEWAY_MODEL_ID = process.env.GATEWAY_MODEL_ID || "deepseek-flash";
const RUN_TIMEOUT_MS = positiveInt(process.env.AGENT_TIMEOUT_MS, 60_000);
const MAX_TOKENS = positiveInt(process.env.AGENT_MAX_TOKENS, 1024);
const MAX_BODY_BYTES = 1 << 20;
const SYSTEM_PROMPT =
  process.env.AGENT_SYSTEM_PROMPT ||
  "You are a helpful assistant. Answer the user's request directly and concisely.";

const runs = new Map();
const registry = new Registry();
collectDefaultMetrics({ register: registry });

const agentRunsTotal = new Counter({
  name: "agent_runs_total",
  help: "Total number of agent runs grouped by terminal status and tenant.",
  labelNames: ["status", "tenant"],
  registers: [registry],
});

const agentRunDurationMs = new Histogram({
  name: "agent_run_duration_ms",
  help: "Agent run duration in milliseconds grouped by tenant.",
  labelNames: ["tenant"],
  buckets: [50, 100, 250, 500, 1000, 2500, 5000, 10000, 30000, 60000, 120000],
  registers: [registry],
});

const { models, model } = buildGatewayModel();

function positiveInt(value, fallback) {
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed > 0 ? Math.floor(parsed) : fallback;
}

function normalizeGatewayBaseUrl(raw) {
  const trimmed = String(raw).trim().replace(/\/+$/, "");
  return /\/v1$/i.test(trimmed) ? trimmed : `${trimmed}/v1`;
}

function buildGatewayModel() {
  const gatewayModel = {
    id: GATEWAY_MODEL_ID,
    name: GATEWAY_MODEL_ID,
    api: "openai-completions",
    provider: PROVIDER_ID,
    baseUrl: GATEWAY_BASE_URL,
    reasoning: false,
    compat: {
      supportsStore: false,
      supportsDeveloperRole: false,
      maxTokensField: "max_tokens",
      supportsUsageInStreaming: true,
      supportsStrictMode: false,
    },
    input: ["text"],
    cost: {
      input: 0,
      output: 0,
      cacheRead: 0,
      cacheWrite: 0,
    },
    contextWindow: 64_000,
    maxTokens: MAX_TOKENS,
  };

  const provider = createProvider({
    id: PROVIDER_ID,
    name: "Local LiteLLM Gateway",
    baseUrl: GATEWAY_BASE_URL,
    auth: {
      apiKey: envApiKeyAuth("Gateway API key", ["GATEWAY_API_KEY"]),
    },
    models: [gatewayModel],
    api: openAICompletionsApi(),
  });

  const modelRegistry = createModels();
  modelRegistry.setProvider(provider);
  const resolved = modelRegistry.getModel(PROVIDER_ID, GATEWAY_MODEL_ID);
  if (!resolved) {
    throw new Error(`Gateway model not found: ${GATEWAY_MODEL_ID}`);
  }
  return { models: modelRegistry, model: resolved };
}

function jsonResponse(res, status, body) {
  const payload = `${JSON.stringify(body)}\n`;
  res.writeHead(status, {
    "Content-Type": "application/json; charset=utf-8",
    "Content-Length": Buffer.byteLength(payload),
    "Cache-Control": "no-store",
  });
  res.end(payload);
}

function textResponse(res, status, body, contentType) {
  res.writeHead(status, {
    "Content-Type": contentType,
    "Content-Length": Buffer.byteLength(body),
    "Cache-Control": "no-store",
  });
  res.end(body);
}

async function readJsonBody(req) {
  const chunks = [];
  let size = 0;
  for await (const chunk of req) {
    size += chunk.length;
    if (size > MAX_BODY_BYTES) {
      const error = new Error("request body is too large");
      error.statusCode = 413;
      throw error;
    }
    chunks.push(chunk);
  }
  if (size === 0) {
    const error = new Error("request body is required");
    error.statusCode = 400;
    throw error;
  }
  try {
    return JSON.parse(Buffer.concat(chunks).toString("utf8"));
  } catch {
    const error = new Error("request body must be valid JSON");
    error.statusCode = 400;
    throw error;
  }
}

function runFilePath(runId) {
  if (!/^[A-Za-z0-9_-]{1,128}$/.test(runId)) return null;
  return join(RUNS_DIR, `${runId}.json`);
}

async function saveRun(run) {
  const target = runFilePath(run.run_id);
  if (!target) throw new Error("invalid run id");
  const temp = `${target}.${process.pid}.${randomUUID()}.tmp`;
  await writeFile(temp, `${JSON.stringify(run, null, 2)}\n`, "utf8");
  await rename(temp, target);
  runs.set(run.run_id, run);
}

async function loadRun(runId) {
  if (runs.has(runId)) return runs.get(runId);
  const target = runFilePath(runId);
  if (!target) return null;
  try {
    const raw = await readFile(target, "utf8");
    const run = JSON.parse(raw);
    if (run && run.run_id === runId) {
      runs.set(runId, run);
      return run;
    }
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
  }
  return null;
}

function extractText(message) {
  if (!message || !Array.isArray(message.content)) return "";
  return message.content
    .filter((part) => part && part.type === "text" && typeof part.text === "string")
    .map((part) => part.text)
    .join("")
    .trim();
}

function extractUsage(message) {
  const usage = message?.usage;
  if (!usage || typeof usage !== "object") return null;
  return {
    input_tokens: Number(usage.input) || 0,
    output_tokens: Number(usage.output) || 0,
    cache_read_tokens: Number(usage.cacheRead) || 0,
    cache_write_tokens: Number(usage.cacheWrite) || 0,
    total_tokens: Number(usage.totalTokens) || 0,
  };
}

function convertToLlm(messages) {
  return messages.filter(
    (message) =>
      message &&
      ["system", "user", "assistant", "toolResult"].includes(message.role),
  );
}

async function runPi(input) {
  if (!process.env.GATEWAY_API_KEY) {
    throw new Error("GATEWAY_API_KEY is not configured");
  }

  const controller = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, RUN_TIMEOUT_MS);

  try {
    const messages = await runAgentLoop(
      [
        { role: "system", content: SYSTEM_PROMPT, timestamp: Date.now() },
        { role: "user", content: input, timestamp: Date.now() },
      ],
      { messages: [], tools: [] },
      {
        model,
        maxTokens: MAX_TOKENS,
        convertToLlm,
      },
      async () => {},
      controller.signal,
      models.streamSimple.bind(models),
    );

    const assistants = messages.filter((message) => message?.role === "assistant");
    const last = assistants[assistants.length - 1];
    if (!last) throw new Error("model returned no assistant message");

    if (last.stopReason === "error" || last.stopReason === "aborted") {
      if (timedOut) {
        throw new Error(`model request timed out after ${RUN_TIMEOUT_MS}ms`);
      }
      throw new Error(last.errorMessage || `model stopped with ${last.stopReason}`);
    }

    const output = extractText(last);
    if (!output) {
      if (last.stopReason === "length") {
        throw new Error("model output was truncated before producing text");
      }
      throw new Error("model returned empty output");
    }

    return {
      output,
      usage: extractUsage(last),
      model: last.model || GATEWAY_MODEL_ID,
    };
  } finally {
    clearTimeout(timer);
  }
}

function observeRun(run) {
  agentRunsTotal.inc({ status: run.status, tenant: run.tenant });
  agentRunDurationMs.observe({ tenant: run.tenant }, run.duration_ms ?? 0);
}

async function executeRun({ run_id, input, tenant, startedAt }) {
  const running = {
    run_id,
    tenant,
    input,
    status: "running",
    output: "",
    error: null,
    created_at: new Date(startedAt).toISOString(),
    updated_at: new Date(startedAt).toISOString(),
    duration_ms: null,
    model: GATEWAY_MODEL_ID,
    usage: null,
  };
  await saveRun(running);

  try {
    const result = await runPi(input);
    const finishedAt = Date.now();
    const completed = {
      ...running,
      status: "completed",
      output: result.output,
      error: null,
      updated_at: new Date(finishedAt).toISOString(),
      duration_ms: finishedAt - startedAt,
      model: result.model,
      usage: result.usage,
    };
    await saveRun(completed);
    observeRun(completed);
    return completed;
  } catch (error) {
    const finishedAt = Date.now();
    const failed = {
      ...running,
      status: "failed",
      output: "",
      error: error instanceof Error ? error.message : String(error),
      updated_at: new Date(finishedAt).toISOString(),
      duration_ms: finishedAt - startedAt,
    };
    await saveRun(failed);
    observeRun(failed);
    return failed;
  }
}

async function handleRequest(req, res) {
  const url = new URL(req.url || "/", `http://${req.headers.host || "localhost"}`);
  const method = req.method || "GET";

  if (method === "GET" && url.pathname === "/health") {
    jsonResponse(res, 200, {
      status: "ok",
      service: "pi-agent",
      model: GATEWAY_MODEL_ID,
    });
    return;
  }

  if (method === "GET" && url.pathname === "/metrics") {
    textResponse(res, 200, await registry.metrics(), registry.contentType);
    return;
  }

  if (method === "POST" && url.pathname === "/v1/runs") {
    let body;
    try {
      body = await readJsonBody(req);
    } catch (error) {
      jsonResponse(res, error.statusCode || 400, {
        error: "invalid_request",
        message: error.message,
      });
      return;
    }

    const input = typeof body.input === "string" ? body.input.trim() : "";
    const tenant = typeof body.tenant === "string" ? body.tenant.trim() : "";
    if (!input) {
      jsonResponse(res, 400, {
        error: "invalid_request",
        message: "input must be a non-empty string",
      });
      return;
    }
    if (input.length > 20_000) {
      jsonResponse(res, 400, {
        error: "invalid_request",
        message: "input must be at most 20000 characters",
      });
      return;
    }
    if (!tenant) {
      jsonResponse(res, 400, {
        error: "invalid_request",
        message: "tenant must be a non-empty string",
      });
      return;
    }
    if (tenant.length > 100) {
      jsonResponse(res, 400, {
        error: "invalid_request",
        message: "tenant must be at most 100 characters",
      });
      return;
    }

    const startedAt = Date.now();
    const runId = `run_${randomUUID().replace(/-/g, "")}`;
    const run = await executeRun({ run_id: runId, input, tenant, startedAt });
    jsonResponse(res, run.status === "completed" ? 200 : 500, run);
    return;
  }

  const runMatch = url.pathname.match(/^\/v1\/runs\/([^/]+)$/);
  if (method === "GET" && runMatch) {
    let runId;
    try {
      runId = decodeURIComponent(runMatch[1]);
    } catch {
      jsonResponse(res, 400, { error: "invalid_request", message: "invalid run id" });
      return;
    }
    const run = await loadRun(runId);
    if (!run) {
      jsonResponse(res, 404, { error: "run_not_found", message: "run not found" });
      return;
    }
    jsonResponse(res, 200, run);
    return;
  }

  jsonResponse(res, 404, { error: "not_found", message: "route not found" });
}

async function main() {
  await mkdir(RUNS_DIR, { recursive: true });
  const server = createServer((req, res) => {
    handleRequest(req, res).catch((error) => {
      console.error("[agent] request failed:", error instanceof Error ? error.message : String(error));
      if (!res.headersSent) {
        jsonResponse(res, 500, {
          error: "internal_error",
          message: "internal server error",
        });
      } else {
        res.end();
      }
    });
  });

  const shutdown = () => {
    server.close(() => process.exit(0));
    setTimeout(() => process.exit(0), 5_000).unref();
  };
  process.on("SIGTERM", shutdown);
  process.on("SIGINT", shutdown);

  server.listen(PORT, HOST, () => {
    console.log(`[agent] listening on http://${HOST}:${PORT}`);
    console.log(`[agent] gateway=${GATEWAY_BASE_URL} model=${GATEWAY_MODEL_ID}`);
    console.log(`[agent] data_dir=${DATA_DIR}`);
  });
}

main().catch((error) => {
  console.error("[agent] startup failed:", error instanceof Error ? error.message : String(error));
  process.exit(1);
});
