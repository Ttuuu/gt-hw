export type CallKind = "message" | "model" | "tool" | "agent" | "plan";

export interface TraceCall {
  id: string;
  turnId: string;
  parentId: string | null;
  type: string;
  kind: CallKind;
  name: string;
  toolName: string | null;
  model: string | null;
  status: string;
  startedAt: string;
  endedAt: string;
  startedAtMs: number;
  endedAtMs: number;
  durationMs: number;
  summary: string;
  detail: string;
  error: string | null;
}

export interface TraceTurn {
  id: string;
  ordinal: number;
  status: string;
  startedAt: string;
  endedAt: string;
  startedAtMs: number;
  endedAtMs: number;
  durationMs: number;
  userMessage: string;
  calls: TraceCall[];
}

export interface TraceSummary {
  turnCount: number;
  callCount: number;
  modelCallCount: number;
  toolCallCount: number;
  errorCount: number;
  eventCount: number;
}

export interface TraceDocument {
  schemaVersion: string;
  session: {
    id: string;
    source: string;
    sourceName: string;
    model: string | null;
    provider: string | null;
    cwd: string;
    startedAt: string;
    endedAt: string;
    startedAtMs: number;
    endedAtMs: number;
    durationMs: number;
  };
  summary: TraceSummary;
  turns: TraceTurn[];
  calls: TraceCall[];
  diagnostics: {
    malformedLineCount: number;
    unknownItemCount: number;
    truncatedDetailCount: number;
    [key: string]: unknown;
  };
}

export interface TimelineRow {
  call: TraceCall;
  depth: number;
  offsetPercent: number;
  widthPercent: number;
}

export interface TraceFilters {
  types: string[];
  status: "all" | "completed" | "error";
  query: string;
}
