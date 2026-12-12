import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";

import App from "../src/App.vue";
import type { TraceDocument } from "../src/types";
import { traceFixture } from "./fixture";

const emptyTrace: TraceDocument = {
  ...traceFixture,
  summary: {
    turnCount: 0,
    callCount: 0,
    modelCallCount: 0,
    toolCallCount: 0,
    errorCount: 0,
    eventCount: 0,
  },
  turns: [],
  calls: [],
};

const stubs = {
  "el-result": {
    template: "<div>{{ title }} {{ subTitle }}</div>",
    props: ["title", "subTitle"],
  },
  "el-select": { template: "<div><slot /></div>" },
  "el-option": true,
  "el-segmented": true,
  "el-input": true,
  "el-button": true,
  SummaryCards: true,
  TimelineView: {
    props: ["trace"],
    template:
      '<div v-if="trace.calls.length === 0">当前筛选条件下没有调用</div>',
  },
  CallDrawer: true,
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("App data states", () => {
  it("shows an explicit empty state when the trace has no calls", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => emptyTrace,
      }),
    );

    const wrapper = mount(App, {
      global: {
        stubs,
        directives: { loading: () => {} },
      },
    });
    await flushPromises();

    expect(wrapper.text()).toContain("当前筛选条件下没有调用");
    expect(wrapper.text()).toContain("sample-session.jsonl");
  });

  it("shows a load error instead of pretending data exists", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("network down")));

    const wrapper = mount(App, {
      global: {
        stubs,
        directives: { loading: () => {} },
      },
    });
    await flushPromises();

    expect(wrapper.text()).toContain("轨迹数据加载失败");
    expect(wrapper.text()).toContain("network down");
  });

  it("accepts non-Error load failures without hiding the failure", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue("offline"));

    const wrapper = mount(App, {
      global: {
        stubs,
        directives: { loading: () => {} },
      },
    });
    await flushPromises();

    expect(wrapper.text()).toContain("轨迹数据加载失败");
    expect(wrapper.text()).toContain("offline");
  });
});
