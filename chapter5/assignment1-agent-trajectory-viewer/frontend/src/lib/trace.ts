import type {
  TraceCall,
  TraceDocument,
  TraceFilters,
  TimelineRow,
} from "../types";

export function formatDuration(durationMs: number): string {
  if (!Number.isFinite(durationMs) || durationMs <= 0) {
    return "0 ms";
  }
  if (durationMs < 1_000) {
    return `${Math.round(durationMs)} ms`;
  }
  if (durationMs < 60_000) {
    return `${(durationMs / 1_000).toFixed(1)} 秒`;
  }
  const minutes = Math.floor(durationMs / 60_000);
  const seconds = (durationMs % 60_000) / 1_000;
  return `${minutes} 分 ${seconds.toFixed(1)} 秒`;
}

export function formatClock(isoTimestamp: string): string {
  return isoTimestamp.slice(11, 23);
}

export function getAvailableTypes(trace: TraceDocument): string[] {
  return [...new Set(trace.calls.map((call) => call.type))].sort();
}

export function createTicks(durationMs: number, maxIntervals = 5): number[] {
  const safeDuration = Math.max(0, durationMs);
  const intervals = Math.max(1, maxIntervals);
  const rawStep = safeDuration / intervals;
  const magnitude = Math.max(1, 10 ** Math.floor(Math.log10(Math.max(rawStep, 1))));
  const normalized = rawStep / magnitude;
  const niceNormalized =
    normalized <= 1 ? 1 : normalized <= 2 ? 2 : normalized <= 5 ? 5 : 10;
  const step = Math.max(1, niceNormalized * magnitude);
  const values: number[] = [];
  for (let value = 0; value < safeDuration; value += step) {
    values.push(value);
  }
  values.push(safeDuration);
  return values;
}

export function matchesCall(call: TraceCall, filters: TraceFilters): boolean {
  if (filters.types.length > 0 && !filters.types.includes(call.type)) {
    return false;
  }
  if (filters.status === "error" && call.status !== "error") {
    return false;
  }
  if (filters.status === "completed" && call.status === "error") {
    return false;
  }
  const query = filters.query.trim().toLocaleLowerCase();
  if (!query) {
    return true;
  }
  return [
    call.type,
    call.name,
    call.toolName,
    call.model,
    call.summary,
    call.detail,
    call.error,
  ]
    .filter(Boolean)
    .some((value) => String(value).toLocaleLowerCase().includes(query));
}

export function filterTrace(trace: TraceDocument, filters: TraceFilters): TraceDocument {
  const calls = trace.calls.filter((call) => matchesCall(call, filters));
  const turns = trace.turns
    .map((turn) => {
      const turnCalls = turn.calls.filter((call) => matchesCall(call, filters));
      return {
        ...turn,
        calls: turnCalls,
      };
    })
    .filter((turn) => turn.calls.length > 0);
  return {
    ...trace,
    calls,
    turns,
    summary: {
      ...trace.summary,
      turnCount: turns.length,
      callCount: calls.length,
      modelCallCount: calls.filter((call) => call.kind === "model").length,
      toolCallCount: calls.filter(
        (call) => call.kind === "tool" || call.kind === "agent",
      ).length,
      errorCount: calls.filter((call) => call.status === "error").length,
      eventCount: calls.length,
    },
  };
}

export function buildTimelineRows(
  trace: TraceDocument,
  filters: TraceFilters,
): TimelineRow[] {
  const filtered = filterTrace(trace, filters);
  const visibleIds = new Set(filtered.calls.map((call) => call.id));
  const totalDuration = Math.max(trace.session.durationMs, 1);
  return filtered.calls.map((call) => {
    const offset = Math.max(0, call.startedAtMs - trace.session.startedAtMs);
    const width = Math.max(0, call.endedAtMs - call.startedAtMs);
    return {
      call,
      depth: call.parentId && visibleIds.has(call.parentId) ? 1 : 0,
      offsetPercent: Math.min(100, (offset / totalDuration) * 100),
      widthPercent: Math.min(
        Math.max(0.6, (width / totalDuration) * 100),
        100,
      ),
    };
  });
}

export function typeLabel(type: string): string {
  const labels: Record<string, string> = {
    "message.user": "用户消息",
    "model.reasoning": "模型推理",
    "model.response": "模型回答",
    "tool.command": "Shell",
    "tool.file_change": "文件变更",
    "tool.mcp": "MCP 工具",
    "agent.collab": "子 Agent",
    plan: "计划",
  };
  return labels[type] ?? type;
}

export function callTone(type: string): string {
  if (type === "tool.command") return "command";
  if (type === "tool.file_change") return "file";
  if (type === "model.reasoning") return "reasoning";
  if (type === "model.response") return "response";
  if (type === "message.user") return "user";
  if (type === "agent.collab") return "agent";
  return "neutral";
}
