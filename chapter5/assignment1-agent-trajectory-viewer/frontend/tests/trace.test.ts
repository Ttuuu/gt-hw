import { describe, expect, it } from "vitest";

import {
  buildTimelineRows,
  callTone,
  createTicks,
  filterTrace,
  formatClock,
  formatDuration,
  getAvailableTypes,
  matchesCall,
  typeLabel,
} from "../src/lib/trace";
import { traceFixture } from "./fixture";

describe("trace timeline helpers", () => {
  it("formats millisecond durations for summary and call rows", () => {
    expect(formatDuration(250)).toBe("250 ms");
    expect(formatDuration(3_000)).toBe("3.0 秒");
    expect(formatDuration(62_345)).toBe("1 分 2.3 秒");
    expect(formatDuration(0)).toBe("0 ms");
    expect(formatDuration(-1)).toBe("0 ms");
    expect(formatDuration(Number.NaN)).toBe("0 ms");
  });

  it("formats UTC clock labels from Codex ISO timestamps", () => {
    expect(formatClock("2027-01-15T08:00:03.500Z")).toBe("08:00:03.500");
  });

  it("positions calls on the session timeline and derives parent depth", () => {
    const rows = buildTimelineRows(traceFixture, {
      types: [],
      status: "all",
      query: "",
    });

    expect(rows).toHaveLength(3);
    expect(rows[0].offsetPercent).toBe(10);
    expect(rows[0].widthPercent).toBe(20);
    expect(rows[1].depth).toBe(1);
    expect(rows[1].offsetPercent).toBe(35);
    expect(rows[2].offsetPercent).toBe(60);
  });

  it("falls back to root depth when a parent call is filtered out", () => {
    const rows = buildTimelineRows(traceFixture, {
      types: ["tool.command"],
      status: "all",
      query: "",
    });

    expect(rows).toHaveLength(1);
    expect(rows[0].call.id).toBe("cmd-1");
    expect(rows[0].depth).toBe(0);
  });

  it("filters by type, status and text while preserving turn context", () => {
    const filtered = filterTrace(traceFixture, {
      types: ["tool.command"],
      status: "error",
      query: "pytest",
    });

    expect(filtered.calls.map((call) => call.id)).toEqual(["cmd-1"]);
    expect(filtered.turns).toHaveLength(1);
    expect(filtered.turns[0].calls.map((call) => call.id)).toEqual(["cmd-1"]);
    expect(filtered.summary.callCount).toBe(1);
  });

  it("covers filter mismatch and text matching branches", () => {
    const command = traceFixture.calls[1];
    const reasoning = traceFixture.calls[0];

    expect(
      matchesCall(command, { types: ["model.response"], status: "all", query: "" }),
    ).toBe(false);
    expect(
      matchesCall(reasoning, { types: [], status: "error", query: "" }),
    ).toBe(false);
    expect(
      matchesCall(traceFixture.calls[1], {
        types: [],
        status: "completed",
        query: "",
      }),
    ).toBe(false);
    expect(
      matchesCall(command, { types: [], status: "all", query: "pytest" }),
    ).toBe(true);
    expect(
      matchesCall(command, { types: [], status: "all", query: "not-present" }),
    ).toBe(false);
  });

  it("returns event types and at most five timeline ticks", () => {
    expect(getAvailableTypes(traceFixture)).toEqual([
      "model.reasoning",
      "model.response",
      "tool.command",
    ]);
    expect(createTicks(10_000, 5)).toEqual([0, 2_000, 4_000, 6_000, 8_000, 10_000]);
    expect(createTicks(0)).toEqual([0]);
    expect(createTicks(-10, 0)).toEqual([0]);
  });

  it("labels known and unknown call types and assigns timeline tones", () => {
    expect(typeLabel("tool.command")).toBe("Shell");
    expect(typeLabel("custom.event")).toBe("custom.event");
    expect(callTone("tool.command")).toBe("command");
    expect(callTone("tool.file_change")).toBe("file");
    expect(callTone("model.reasoning")).toBe("reasoning");
    expect(callTone("model.response")).toBe("response");
    expect(callTone("message.user")).toBe("user");
    expect(callTone("agent.collab")).toBe("agent");
    expect(callTone("plan")).toBe("neutral");
  });
});
