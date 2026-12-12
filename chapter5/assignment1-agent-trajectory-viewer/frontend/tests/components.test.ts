import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import CallDrawer from "../src/components/CallDrawer.vue";
import SummaryCards from "../src/components/SummaryCards.vue";
import TimelineView from "../src/components/TimelineView.vue";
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

describe("trajectory components", () => {
  it("renders the four required summary metrics", () => {
    const wrapper = mount(SummaryCards, {
      props: { trace: traceFixture },
    });

    expect(wrapper.text()).toContain("总运行时长");
    expect(wrapper.text()).toContain("10.0 秒");
    expect(wrapper.text()).toContain("对话轮次");
    expect(wrapper.text()).toContain("3");
    expect(wrapper.text()).toContain("失败调用");
  });

  it("renders timeline rows and emits the selected call", async () => {
    const wrapper = mount(TimelineView, {
      props: {
        trace: traceFixture,
        filters: { types: [], status: "all", query: "" },
        collapsedTurns: new Set<string>(),
      },
      global: {
        stubs: {
          "el-tag": true,
          "el-icon": true,
          "el-tooltip": true,
        },
      },
    });

    const rows = wrapper.findAll('[data-testid="call-row"]');
    expect(rows).toHaveLength(3);
    expect(rows[1].text()).toContain("1 failed");
    await rows[1].trigger("click");
    expect(wrapper.emitted("select")?.[0]?.[0]).toMatchObject({ id: "cmd-1" });
  });

  it("emits turn toggle and keyboard selection events", async () => {
    const wrapper = mount(TimelineView, {
      props: {
        trace: traceFixture,
        filters: { types: [], status: "all", query: "" },
        collapsedTurns: new Set<string>(),
      },
      global: {
        stubs: {
          "el-tag": true,
        },
      },
    });

    await wrapper.get(".turn-toggle").trigger("click");
    expect(wrapper.emitted("toggleTurn")?.[0]).toEqual(["turn-1"]);

    await wrapper.get('[data-testid="call-row"]').trigger("keydown.enter");
    expect(wrapper.emitted("select")?.[0]?.[0]).toMatchObject({ id: "reason-1" });
  });

  it("hides calls for collapsed turns", () => {
    const wrapper = mount(TimelineView, {
      props: {
        trace: traceFixture,
        filters: { types: [], status: "all", query: "" },
        collapsedTurns: new Set(["turn-1"]),
      },
      global: {
        stubs: {
          "el-tag": true,
          "el-icon": true,
          "el-tooltip": true,
        },
      },
    });

    expect(wrapper.findAll('[data-testid="call-row"]')).toHaveLength(0);
    expect(wrapper.text()).toContain("读取并修复计算器");
  });

  it("shows empty states when filters and the trace have no calls", () => {
    const filtered = mount(TimelineView, {
      props: {
        trace: traceFixture,
        filters: { types: ["missing.type"], status: "all", query: "" },
        collapsedTurns: new Set<string>(),
      },
      global: {
        stubs: {
          "el-tag": true,
        },
      },
    });

    expect(filtered.text()).toContain("当前筛选条件下本轮没有调用");
    expect(filtered.text()).toContain("当前筛选条件下没有调用");

    const empty = mount(TimelineView, {
      props: {
        trace: emptyTrace,
        filters: { types: [], status: "all", query: "" },
        collapsedTurns: new Set<string>(),
      },
      global: {
        stubs: {
          "el-tag": true,
        },
      },
    });

    expect(empty.text()).toContain("当前筛选条件下没有调用");
  });

  it("shows call metadata, timing and error in the drawer", () => {
    const wrapper = mount(CallDrawer, {
      props: {
        call: traceFixture.calls[1],
      },
      global: {
        stubs: {
          "el-drawer": {
            template: "<div><slot /></div>",
          },
          "el-tag": true,
          "el-descriptions": {
            template: "<div><slot /></div>",
          },
          "el-descriptions-item": {
            template: "<div><slot /></div>",
          },
          "el-alert": {
            template: "<div>{{ title }} {{ description }}</div>",
            props: ["title", "description"],
          },
        },
      },
    });

    expect(wrapper.text()).toContain("tool.command");
    expect(wrapper.text()).toContain("08:00:03.500");
    expect(wrapper.text()).toContain("2.0 秒");
    expect(wrapper.text()).toContain("命令退出码 1");
    expect(wrapper.text()).toContain("python3 -m pytest");
  });

  it("renders a closed drawer safely and emits close when dismissed", async () => {
    const closed = mount(CallDrawer, {
      props: { call: null },
      global: {
        stubs: {
          "el-drawer": {
            props: ["modelValue", "title"],
            template: "<div>{{ title }}</div>",
          },
          "el-tag": true,
          "el-alert": true,
          "el-descriptions": true,
          "el-descriptions-item": true,
        },
      },
    });

    expect(closed.text()).toContain("调用详情");

    const opened = mount(CallDrawer, {
      props: { call: traceFixture.calls[0] },
      global: {
        stubs: {
          "el-drawer": {
            props: ["modelValue", "title"],
            emits: ["update:modelValue"],
            template:
              '<div><button class="close" @click="$emit(\'update:modelValue\', false)">close</button><slot /></div>',
          },
          "el-tag": true,
          "el-descriptions": { template: "<div><slot /></div>" },
          "el-descriptions-item": { template: "<div><slot /></div>" },
          "el-alert": true,
        },
      },
    });

    await opened.get(".close").trigger("click");
    expect(opened.emitted("close")).toHaveLength(1);
  });
});
